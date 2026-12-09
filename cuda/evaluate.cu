// One lane per (angle assignment, root). Adjacent lanes read adjacent roots.
#include "factor_plan.hpp"
#include <limits>
#include <map>
#include <new>
#include <initializer_list>
#include <cuda_runtime.h>
#include <cstdint>

template<unsigned P>
__device__ unsigned add_product(unsigned z, unsigned a, unsigned b) {
    return (z + static_cast<uint64_t>(a) * b) % P;
}

template<unsigned P>
__global__ void evaluate(const int2 *angles, int degree, int roots,
                         const unsigned *powers, unsigned long long *sum) {
    int root = blockIdx.x * blockDim.x + threadIdx.x;
    if (root >= roots) return;
    int mask = roots - 1;
    int a = angles[blockIdx.y].x, b = angles[blockIdx.y].y;
    int shift = a + 2*b, cap = degree - 1 - shift;
    unsigned v[64] = {};
    v[0] = 1;
    // Gaussian binomial [a+b choose b], using Pascal at every root including 1.
    for (int n = 1; n <= a+b; ++n)
        for (int k = min(n,b); k > 0; --k)
            v[k] = add_product<P>(v[k], powers[(root*(n-k)) & mask], v[k-1]);
    unsigned scalar = add_product<P>(0, v[b], powers[(-root*b*b) & mask]);
    v[0] = scalar;
    for (int x = 1; x <= cap; ++x) v[x] = 0;
    for (int last : {0, a}) {
        for (int k = -b; k <= last; ++k) {
            unsigned factor = powers[(root*k) & mask];
            for (int x = 1; x <= cap; ++x)
                v[x] = add_product<P>(v[x], factor, v[x-1]);
        }
    }
    for (int x = 0; x <= cap; ++x)
        atomicAdd(sum + (shift+x)*roots + root, static_cast<unsigned long long>(v[x]));
}

extern "C" int fk_evaluate(unsigned prime, int degree, int roots, int states,
                           const int2 *angles, const unsigned *powers,
                           unsigned long long *sum, cudaStream_t stream) {
    if (degree < 1 || degree > 64) return cudaErrorInvalidValue;
    dim3 grid((roots+63)/64, states);
    #define LAUNCH(P) case P: evaluate<P><<<grid,64,0,stream>>>(angles,degree,roots,powers,sum); break
    switch (prime) {
        LAUNCH(998244353);
        LAUNCH(469762049);
        LAUNCH(167772161);
        LAUNCH(1224736769);
        default: return cudaErrorInvalidValue;
    }
    return cudaGetLastError();
}

// These entry points accept host buffers so notebook users need only the CUDA driver.
extern "C" const char *fk_cuda_probe() {
    cudaFuncAttributes attributes;
    cudaError_t status = cudaFuncGetAttributes(&attributes, evaluate<998244353>);
    return status == cudaSuccess ? nullptr : cudaGetErrorString(status);
}

#define CHECK_CUDA(call) do { cudaError_t s = (call); if (s != cudaSuccess) return cudaGetErrorString(s); } while (0)

template<class T> struct DeviceBuffer {
    T *ptr = nullptr;
    size_t capacity = 0;
    cudaError_t reserve(size_t count) {
        if (count <= capacity) return cudaSuccess;
        if (ptr) {
            cudaError_t status = cudaFree(ptr);
            if (status != cudaSuccess) return status;
            ptr = nullptr;
            capacity = 0;
        }
        cudaError_t status = cudaMalloc(&ptr, count * sizeof(T));
        if (status == cudaSuccess) capacity = count;
        return status;
    }
    cudaError_t upload(const T *data, size_t count) {
        cudaError_t status = reserve(count);
        if (status != cudaSuccess) return status;
        return cudaMemcpy(ptr, data, count * sizeof(T), cudaMemcpyHostToDevice);
    }
    ~DeviceBuffer() { if (ptr) cudaFree(ptr); }
};

// Coalesced scratch: adjacent lanes work on consecutive roots of unity.
// A series is multiplied by (1 - x*q^start) or its formal inverse in place.
__device__ void apply_factor(unsigned *series, int stride, int low, int cap,
                             int length, int start, bool inverse, unsigned p,
                             unsigned root, unsigned mask,
                             const unsigned *powers) {
  for (int j = 0; j < length; ++j) {
    unsigned a = powers[(root * (unsigned(start) + j)) & mask];
    if (!inverse)
      a = p - a;
    for (int step = 0; step < cap - low; ++step) {
      int x = inverse ? low + 1 + step : cap - step;
      size_t i = size_t(x) * stride;
      series[i] = (series[i] + uint64_t(a) * series[i - stride]) % p;
    }
  }
}

// Distinct normalized Gaussian binomials in a batch share their Pascal rows.
__global__ void evaluate_binomials(const int3 *pairs, unsigned *values, int pitch, unsigned *scratch,
                                   int first, int count, unsigned mask, unsigned prime,
                                   const unsigned *powers) {
  int lane = blockIdx.x * blockDim.x + threadIdx.x;
  if (lane >= count) return;
  int3 pair = pairs[blockIdx.y];
  unsigned *row = scratch + size_t(pair.z) * count + lane;
  row[0] = 1;
  for (int j = 1; j <= pair.y; ++j) row[size_t(j)*count] = 0;
  unsigned root = first + lane;
  for (int i = 1; i <= pair.x; ++i)
    for (int j = min(i, pair.y); j > 0; --j) {
      size_t at = size_t(j)*count;
      row[at] = (row[at] + uint64_t(powers[(root*(i-j)) & mask])*row[at-count]) % prime;
    }
  values[size_t(blockIdx.y)*pitch + lane] = row[size_t(pair.y)*count];
}

// Gather each batch into a persistent bit-reversed grid, applying the Laurent
// offset and inverse-transform scale once per contribution. Each cell has one writer.
__global__ void fold_samples(unsigned *grid, const unsigned long long *partial,
                             size_t cells, int count, int first, unsigned roots,
                             unsigned low, unsigned scale, unsigned p, const unsigned *powers) {
  size_t i = size_t(blockIdx.x)*blockDim.x + threadIdx.x;
  if (i >= cells) return;
  unsigned root = first + i%count;
  unsigned reversed = roots == 1 ? 0 : __brev(root) >> (32-__ffs(roots)+1);
  size_t pos = (i/count)*roots + reversed;
  unsigned phase = uint64_t(scale)*powers[(-low*root) & (roots-1)] % p;
  grid[pos] = (grid[pos] + (partial[i] % p)*phase) % p;
}

__global__ void inverse_stage(unsigned *grid, size_t butterflies, unsigned half,
                              unsigned roots, unsigned prime, const unsigned *powers) {
  size_t i = size_t(blockIdx.x)*blockDim.x + threadIdx.x;
  if (i >= butterflies) return;
  unsigned j = i % half;
  size_t left = (i / half)*(2*half) + j;
  unsigned u = grid[left];
  unsigned v = uint64_t(grid[left+half])*powers[(-j*(roots/(2*half))) & (roots-1)] % prime;
  grid[left] = (u+v >= prime) ? u+v-prime : u+v;
  grid[left+half] = u >= v ? u-v : u+prime-v;
}

static cudaError_t inverse_transform(unsigned *grid, size_t cells, unsigned roots,
                                     unsigned prime, const unsigned *powers) {
  for (unsigned half = 1; half < roots; half *= 2) {
    inverse_stage<<<(cells/2 + 255)/256, 256>>>(grid, cells/2, half, roots, prime, powers);
    auto error = cudaGetLastError();
    if (error != cudaSuccess) return error;
  }
  return cudaSuccess;
}

static const char *figure_host(unsigned prime, int degree, int roots, int states,
                                       const int2 *angles, const unsigned *powers,
                                       unsigned long long *sum, unsigned *residues, int low, unsigned scale) {
    DeviceBuffer<int2> assignments;
    DeviceBuffer<unsigned> table;
    DeviceBuffer<unsigned long long> result;
    size_t a = states * sizeof(int2), t = roots * sizeof(unsigned);
    size_t r = static_cast<size_t>(degree) * roots * sizeof(*sum);

    CHECK_CUDA(cudaMalloc(&assignments.ptr, a));
    CHECK_CUDA(cudaMalloc(&table.ptr, t));
    CHECK_CUDA(cudaMalloc(&result.ptr, r));
    CHECK_CUDA(cudaMemcpy(assignments.ptr, angles, a, cudaMemcpyHostToDevice));
    CHECK_CUDA(cudaMemcpy(table.ptr, powers, t, cudaMemcpyHostToDevice));
    CHECK_CUDA(cudaMemset(result.ptr, 0, r));
    CHECK_CUDA(static_cast<cudaError_t>(fk_evaluate(prime, degree, roots, states,
                                     assignments.ptr, table.ptr, result.ptr, nullptr)));
    if (residues) {
      DeviceBuffer<unsigned> grid;
      size_t cells = size_t(degree)*roots;
      CHECK_CUDA(grid.reserve(cells));
      CHECK_CUDA(cudaMemset(grid.ptr, 0, cells*sizeof(unsigned)));
      fold_samples<<<(cells+255)/256,256>>>(grid.ptr, result.ptr, cells, roots, 0,
          roots, low, scale, prime, table.ptr);
      CHECK_CUDA(cudaGetLastError());
      CHECK_CUDA(inverse_transform(grid.ptr, cells, roots, prime, table.ptr));
      CHECK_CUDA(cudaMemcpy(residues, grid.ptr, cells*sizeof(unsigned), cudaMemcpyDeviceToHost));
    } else {
      CHECK_CUDA(cudaMemcpy(sum, result.ptr, r, cudaMemcpyDeviceToHost));
    }
    return nullptr;
}

extern "C" const char *fk_evaluate_host(unsigned p, int degree, int roots, int states,
    const int2 *angles, const unsigned *powers, unsigned long long *sum) {
  return figure_host(p, degree, roots, states, angles, powers, sum, nullptr, 0, 1);
}

extern "C" const char *fk_figure_residues(unsigned p, int degree, int roots, int states,
    const int2 *angles, const unsigned *powers, unsigned *residues, int low, unsigned scale) {
  return figure_host(p, degree, roots, states, angles, powers, nullptr, residues, low, scale);
}

// One lane sums a group at one root. The non-pivot component products
// factor out of the sum; the pivot needs just one x-series per live trie depth.
__global__ void evaluate_groups(unsigned p, int mask, int first, int count,
                                int components, int crossings, int rows,
                                int row_begin, int workspace, int pivot, const int *states,
                                const fk::FactorGroup *groups,
                                const fk::FactorInstruction *instructions,
                                const int *shape, const unsigned *powers,
                                const unsigned *binomials, int bin_pitch, unsigned *scratch, unsigned long long *sum) {
  int lane = blockIdx.x * blockDim.x + threadIdx.x;
  if (lane >= count)
    return;
  unsigned root = first + lane;
  const auto &group = groups[blockIdx.y];
  size_t state_width = 2 + components + size_t(6) * crossings;
  const int *example = states + state_width * group.representative;
  int width = shape[pivot];
  const int *offset = shape + components;
  int total = offset[components - 1] + shape[components - 1];
  unsigned *base = scratch + size_t(blockIdx.y) * workspace * count + lane;
  for (int i = 0; i < workspace; ++i)
    base[size_t(i) * count] = 0;
  for (int c = 0; c < components; ++c)
    if (c != pivot)
      base[size_t(offset[c]) * count] = 1;
  for (int f = 0; f < crossings; ++f) {
    const int *v = example + 2 + components + 6 * f;
    int c = v[0];
    if (c != pivot)
      apply_factor(base + size_t(offset[c]) * count, count, 0,
                   shape[c] - 1 - example[2 + c], v[3], v[4], v[5], p, root,
                   mask, powers);
  }

  for (int op = group.begin; op < group.end; ++op) {
    const auto &ins = instructions[op];
    int depth = ins.depth, length = ins.length, low = ins.low;
    int slot = depth ? total + (depth - 1) * width : offset[pivot];
    unsigned *series = base + size_t(slot) * count;
    if (length == 0) {
      const int *state = states + state_width * ins.start_or_state;
      unsigned scalar = powers[(root * state[1]) & mask];
      if (state[0] < 0)
        scalar = p - scalar;
      for (int f = 0; f < crossings; ++f) {
        const int *v = state + 2 + components + 6 * f;
        int n = v[1], k = v[2];
        if (!k)
          continue;
        if (binomials) {
          scalar = uint64_t(scalar) * binomials[size_t(n)*bin_pitch + lane] % p;
          continue;
        }
        // The final k+1 scratch slots are disjoint from every live series.
        unsigned *bin = base + size_t(workspace - k - 1) * count;
        bin[0] = 1;
        for (int j = 1; j <= k; ++j)
          bin[size_t(j) * count] = 0;
        for (int i = 1; i <= n; ++i) {
          for (int j = min(k, i); j > 0; --j) {
            size_t z = size_t(j) * count;
            bin[z] = (bin[z] + uint64_t(powers[(root * (i - j)) & mask]) *
                                   bin[z - count]) %
                     p;
          }
        }
        scalar = uint64_t(scalar) * bin[size_t(k) * count] % p;
      }
      unsigned &value = series[size_t(low) * count];
      value += scalar;
      if (value >= p)
        value -= p;
    } else {
      apply_factor(series, count, low, width - 1, length, ins.start_or_state,
                   ins.inverse, p, root, mask, powers);
      int parent = depth == 1 ? offset[pivot] : slot - width;
      for (int x = low; x < width; ++x) {
        unsigned &value = base[size_t(parent + x) * count];
        unsigned &child = series[size_t(x) * count];
        value += child;
        if (value >= p)
          value -= p;
        child = 0;
      }
    }
  }

  for (int row = 0; row < rows; ++row) {
    unsigned value = 1;
    int index = row + row_begin;
    for (int c = components - 1; c >= 0 && value; --c) {
      int x = index % shape[c] - (c == pivot ? 0 : example[2 + c]);
      index /= shape[c];
      value =
          x < 0 ? 0 : uint64_t(value) * base[size_t(offset[c] + x) * count] % p;
    }
    if (value)
      atomicAdd(sum + size_t(row) * count + lane, (unsigned long long)value);
  }
}

// One session per computation. Host plans survive CRT passes, while the
// reusable device buffers hold just the active batch and prime.
struct StateSession {
  std::vector<fk::FactorPlan> plans;
  int active_batch = -1;
  unsigned active_prime = 0;
  DeviceBuffer<int> descriptors, shape;
  DeviceBuffer<fk::FactorGroup> groups;
  DeviceBuffer<fk::FactorInstruction> instructions;
  DeviceBuffer<unsigned> powers, scratch, grid, binomials, bin_scratch;
  DeviceBuffer<int3> bin_pairs;
  int pairs = 0, bin_slots = 0;
  std::map<std::pair<int,int>,int> common_ids;
  DeviceBuffer<int3> common_pairs;
  DeviceBuffer<unsigned> common_values;
  int common_slots = 0;
  int row_begin = 0, low = 0;
  unsigned scale = 1;
  DeviceBuffer<unsigned long long> sums;
};

// Cap the prime-wide table. Larger inputs use the tile-local cache.
extern "C" const char *fk_prepare_binomials(StateSession *session, size_t states,
    int components, int crossings, int roots, const int *descriptors) {
  try {
    size_t stride = 2 + components + size_t(6)*crossings;
    std::vector<int3> pairs;
    size_t slots = 0;
    for (size_t i = 0; i < states; ++i) {
      const int *v = descriptors + i*stride + 2 + components;
      for (int f = 0; f < crossings; ++f, v += 6) {
        if (!v[2]) continue;
        auto entry = session->common_ids.emplace(std::make_pair(v[1], v[2]), pairs.size());
        if (!entry.second) continue;
        pairs.push_back(make_int3(v[1], v[2], int(slots)));
        slots += size_t(v[2])+1;
        if (pairs.size() > 65535 || pairs.size()*roots > (8u << 20) || slots > (8u << 20)) {
          session->common_ids.clear();
          return nullptr;
        }
      }
    }
    if (!pairs.empty()) {
      session->common_slots = int(slots);
      CHECK_CUDA(session->common_pairs.upload(pairs.data(), pairs.size()));
    }
    return nullptr;
  } catch (const std::bad_alloc &) {
    return "out of memory";
  }
}

extern "C" StateSession *fk_state_session_create() {
  return new (std::nothrow) StateSession;
}
extern "C" void fk_state_session_destroy(StateSession *session) {
  delete session;
}

extern "C" const char *
fk_session_evaluate(StateSession *session, int batch_index,
                    unsigned prime, int roots, int first_root, int root_count,
                    int components, int crossings, int rows,
                    int base_workspace, int states, const int *host_states,
                    const int *host_shape, const unsigned *host_powers,
                    unsigned long long *host_sum) {
  try {
    if (!session || batch_index < 0)
      return "invalid state session batch";
    fk::FactorPlan transient;
    if (size_t(batch_index) >= session->plans.size()) {
      transient = fk::select_factor_plan(host_states, states, components, crossings, host_shape, rows);
      if (size_t(batch_index) == session->plans.size() && batch_index < 64)
        session->plans.push_back(std::move(transient));
    }
    const auto &plan = size_t(batch_index) < session->plans.size() ? session->plans[batch_index] : transient;
    int pivot = plan.pivot;
    size_t slots = base_workspace + size_t(plan.max_depth) * host_shape[pivot];
    if (slots > std::numeric_limits<int>::max())
      return "factor workspace exceeds indexing capacity";
    int workspace = static_cast<int>(slots);
    const size_t budget = 32u << 20;
    int group_tile =
        std::min(plan.groups.size(), std::max(size_t(1), budget / (4 * slots)));
    size_t bytes_per_root =
        sizeof(*host_sum) * rows + sizeof(unsigned) * slots * group_tile;
    int root_tile = std::min(size_t(root_count),
                             std::max(size_t(1), budget / bytes_per_root));
    if (!session->shape.ptr)
      CHECK_CUDA(session->shape.upload(host_shape, size_t(components) * 2));
    if (session->active_batch != batch_index) {
      size_t stride = 2 + components + size_t(6)*crossings;
      std::vector<int> descriptors(host_states, host_states + states*stride);
      std::map<std::pair<int,int>, int> ids;
      std::vector<int3> pairs;
      size_t slots_needed = 0;
      for (int i = 0; i < states; ++i) {
        int *v = descriptors.data() + i*stride + 2 + components;
        for (int f = 0; f < crossings; ++f, v += 6) {
          if (!v[2]) continue;
          if (session->common_slots) {
            v[1] = session->common_ids.at({v[1], v[2]});
            continue;
          }
          auto [entry, inserted] = ids.emplace(std::make_pair(v[1], v[2]), pairs.size());
          if (inserted) {
            pairs.push_back(make_int3(v[1], v[2], static_cast<int>(slots_needed)));
            slots_needed += size_t(v[2]) + 1;
          }
          v[1] = entry->second;
        }
      }
      // For unusually large pairs the per-group recurrence bounds scratch.
      bool cache = !pairs.empty() && pairs.size() <= 65535 && slots_needed <= budget/4;
      session->pairs = cache ? static_cast<int>(pairs.size()) : 0;
      session->bin_slots = cache ? static_cast<int>(slots_needed) : 0;
      if (cache) CHECK_CUDA(session->bin_pairs.upload(pairs.data(), pairs.size()));
      CHECK_CUDA(session->descriptors.upload((cache || session->common_slots) ? descriptors.data() : host_states, states*stride));
      CHECK_CUDA(session->groups.upload(plan.groups.data(), plan.groups.size()));
      CHECK_CUDA(session->instructions.upload(plan.instructions.data(), plan.instructions.size()));
      session->active_batch = batch_index;
    }
    if (session->active_prime != prime) {
      CHECK_CUDA(session->powers.upload(host_powers, roots));
      if (session->common_slots) {
        size_t pair_count = session->common_ids.size();
        CHECK_CUDA(session->common_values.reserve(pair_count*roots));
        int tile = std::min(size_t(roots), (8u << 20)/size_t(session->common_slots));
        CHECK_CUDA(session->bin_scratch.reserve(size_t(tile)*session->common_slots));
        for (int first = 0; first < roots; first += tile) {
          int count = std::min(tile, roots-first);
          evaluate_binomials<<<dim3((count+63)/64, pair_count),64>>>(
              session->common_pairs.ptr, session->common_values.ptr+first, roots,
              session->bin_scratch.ptr, first, count, roots-1, prime, session->powers.ptr);
          CHECK_CUDA(cudaGetLastError());
        }
      }
      session->active_prime = prime;
    }
    if (session->pairs) {
      root_tile = std::min(size_t(root_tile), std::max(size_t(1),
          budget/(bytes_per_root + sizeof(unsigned)*(session->bin_slots + session->pairs))));
      CHECK_CUDA(session->binomials.reserve(size_t(session->pairs)*root_tile));
      CHECK_CUDA(session->bin_scratch.reserve(size_t(session->bin_slots)*root_tile));
    }
    CHECK_CUDA(session->scratch.reserve(size_t(group_tile) * root_tile * slots));
    CHECK_CUDA(session->sums.reserve(size_t(rows) * root_tile));
    for (int done = 0; done < root_count;) {
      int count = std::min(root_tile, root_count - done);
      size_t pitch = size_t(count) * sizeof(*host_sum);
      CHECK_CUDA(cudaMemset(session->sums.ptr, 0, size_t(rows) * pitch));
      if (session->pairs) {
        evaluate_binomials<<<dim3((count+63)/64, session->pairs),64>>>(
            session->bin_pairs.ptr, session->binomials.ptr, count, session->bin_scratch.ptr,
            first_root+done, count, roots-1, prime, session->powers.ptr);
        CHECK_CUDA(cudaGetLastError());
      }
      for (int begin = 0; begin < static_cast<int>(plan.groups.size());
           begin += group_tile) {
        int batch =
            std::min(group_tile, static_cast<int>(plan.groups.size()) - begin);
        evaluate_groups<<<dim3((count - 1) / 64 + 1, batch), 64>>>(
            prime, roots - 1, first_root + done, count, components, crossings,
            rows, session->row_begin, workspace, pivot, session->descriptors.ptr, session->groups.ptr + begin,
            session->instructions.ptr, session->shape.ptr, session->powers.ptr,
            session->common_slots ? session->common_values.ptr+first_root+done :
                                   (session->pairs ? session->binomials.ptr : nullptr),
            session->common_slots ? roots : count,
            session->scratch.ptr, session->sums.ptr);
        CHECK_CUDA(cudaGetLastError());
      }
      if (!host_sum) {
        size_t cells = size_t(count)*rows;
        fold_samples<<<(cells+255)/256,256>>>(session->grid.ptr, session->sums.ptr,
            cells, count, first_root+done, roots, session->low, session->scale, prime, session->powers.ptr);
        CHECK_CUDA(cudaGetLastError());
      } else CHECK_CUDA(cudaMemcpy2D(host_sum + done,
                              size_t(root_count) * sizeof(*host_sum), session->sums.ptr,
                              pitch, pitch, rows, cudaMemcpyDeviceToHost));
      done += count;
    }
    return nullptr;
  } catch (const std::bad_alloc &) {
    return "out of memory";
  }
}

// Accumulate a complete row tile over all batches before returning residues.
extern "C" const char *fk_residue_batch(StateSession *session, int batch, int last,
    unsigned prime, int roots, int row_begin, int rows, int low, unsigned scale,
    int components, int crossings, int workspace, int states, const int *descriptors,
    const int *shape, const unsigned *powers, unsigned *residues) {
  size_t cells = size_t(rows)*roots;
  if (batch == 0) {
    CHECK_CUDA(session->grid.reserve(cells));
    CHECK_CUDA(cudaMemset(session->grid.ptr, 0, cells*sizeof(unsigned)));
  }
  session->row_begin = row_begin;
  session->low = low;
  session->scale = scale;
  const char *error = fk_session_evaluate(session, batch, prime, roots, 0, roots,
      components, crossings, rows, workspace, states, descriptors, shape, powers, nullptr);
  if (error || !last) return error;
  CHECK_CUDA(inverse_transform(session->grid.ptr, cells, roots, prime, session->powers.ptr));
  CHECK_CUDA(cudaMemcpy(residues, session->grid.ptr, cells*sizeof(unsigned), cudaMemcpyDeviceToHost));
  return nullptr;
}

extern "C" const char *fk_shared_states_host(
    unsigned prime, int roots, int first, int count, int components, int crossings,
    int rows, int workspace, int states, const int *descriptors, const int *shape,
    const unsigned *powers, unsigned long long *sum) {
  StateSession session;
  return fk_session_evaluate(&session, 0, prime, roots, first, count, components,
                             crossings, rows, workspace, states, descriptors,
                             shape, powers, sum);
}

// Preserve the original generic entry point for previously installed Python clients.
extern "C" const char *fk_states_host(
    unsigned prime, int roots, int first, int count, int components, int crossings,
    int rows, int workspace, int states, const int *descriptors, const int *shape,
    const unsigned *powers, unsigned long long *sum) {
  return fk_shared_states_host(prime, roots, first, count, components, crossings,
                               rows, workspace, states, descriptors, shape, powers, sum);
}
