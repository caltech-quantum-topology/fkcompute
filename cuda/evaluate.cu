// One lane per (angle assignment, root). Adjacent lanes read adjacent roots.
#include "factor_plan.hpp"
#include <limits>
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

template<class T> struct DeviceBuffer {
    T *ptr = nullptr;
    ~DeviceBuffer() { if (ptr) cudaFree(ptr); }
};

extern "C" const char *fk_evaluate_host(unsigned prime, int degree, int roots, int states,
                                       const int2 *angles, const unsigned *powers,
                                       unsigned long long *sum) {
    DeviceBuffer<int2> assignments;
    DeviceBuffer<unsigned> table;
    DeviceBuffer<unsigned long long> result;
    size_t a = states * sizeof(int2), t = roots * sizeof(unsigned);
    size_t r = static_cast<size_t>(degree) * roots * sizeof(*sum);
    #define CHECK_CUDA(call) do { cudaError_t s = (call); if (s != cudaSuccess) return cudaGetErrorString(s); } while (0)
    CHECK_CUDA(cudaMalloc(&assignments.ptr, a));
    CHECK_CUDA(cudaMalloc(&table.ptr, t));
    CHECK_CUDA(cudaMalloc(&result.ptr, r));
    CHECK_CUDA(cudaMemcpy(assignments.ptr, angles, a, cudaMemcpyHostToDevice));
    CHECK_CUDA(cudaMemcpy(table.ptr, powers, t, cudaMemcpyHostToDevice));
    CHECK_CUDA(cudaMemset(result.ptr, 0, r));
    CHECK_CUDA(static_cast<cudaError_t>(fk_evaluate(prime, degree, roots, states,
                                     assignments.ptr, table.ptr, result.ptr, nullptr)));
    CHECK_CUDA(cudaMemcpy(sum, result.ptr, r, cudaMemcpyDeviceToHost));
    return nullptr;
}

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

// One lane sums a group at one root. The non-pivot component products
// factor out of the sum; the pivot needs just one x-series per live trie depth.
__global__ void evaluate_groups(unsigned p, int mask, int first, int count,
                                int components, int crossings, int rows,
                                int workspace, int pivot, const int *states,
                                const fk::FactorGroup *groups,
                                const fk::FactorInstruction *instructions,
                                const int *shape, const unsigned *powers,
                                unsigned *scratch, unsigned long long *sum) {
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
    int index = row;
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

// Evaluate a bounded batch across a root range. Upload its plan once and reuse
// scratch between tiles. Return exact residues after the host sums the batches.
extern "C" const char *
fk_shared_states_host(unsigned prime, int roots, int first_root, int root_count,
                      int components, int crossings, int rows,
                      int base_workspace, int states, const int *host_states,
                      const int *host_shape, const unsigned *host_powers,
                      unsigned long long *host_sum) {
  try {
    auto plan = fk::select_factor_plan(host_states, states, components, crossings, host_shape, rows);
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
    DeviceBuffer<int> descriptors, shape;
    DeviceBuffer<fk::FactorGroup> groups;
    DeviceBuffer<fk::FactorInstruction> instructions;
    DeviceBuffer<unsigned> powers, scratch;
    DeviceBuffer<unsigned long long> sums;
    auto upload = [](auto &buffer, auto data, size_t length) -> cudaError_t {
      size_t bytes = length * sizeof(*data);
      cudaError_t status = cudaMalloc(&buffer.ptr, bytes);
      if (status != cudaSuccess)
        return status;
      return cudaMemcpy(buffer.ptr, data, bytes, cudaMemcpyHostToDevice);
    };
    CHECK_CUDA(
        upload(descriptors, host_states,
               size_t(states) * (2 + components + size_t(6) * crossings)));
    CHECK_CUDA(upload(groups, plan.groups.data(), plan.groups.size()));
    CHECK_CUDA(upload(instructions, plan.instructions.data(),
                      plan.instructions.size()));
    CHECK_CUDA(upload(shape, host_shape, size_t(components) * 2));
    CHECK_CUDA(upload(powers, host_powers, roots));
    CHECK_CUDA(cudaMalloc(&scratch.ptr, size_t(group_tile) * root_tile * slots *
                                            sizeof(unsigned)));
    CHECK_CUDA(
        cudaMalloc(&sums.ptr, size_t(rows) * root_tile * sizeof(*host_sum)));
    for (int done = 0; done < root_count;) {
      int count = std::min(root_tile, root_count - done);
      size_t pitch = size_t(count) * sizeof(*host_sum);
      CHECK_CUDA(cudaMemset(sums.ptr, 0, size_t(rows) * pitch));
      for (int begin = 0; begin < static_cast<int>(plan.groups.size());
           begin += group_tile) {
        int batch =
            std::min(group_tile, static_cast<int>(plan.groups.size()) - begin);
        evaluate_groups<<<dim3((count - 1) / 64 + 1, batch), 64>>>(
            prime, roots - 1, first_root + done, count, components, crossings,
            rows, workspace, pivot, descriptors.ptr, groups.ptr + begin,
            instructions.ptr, shape.ptr, powers.ptr, scratch.ptr, sums.ptr);
        CHECK_CUDA(cudaGetLastError());
      }
      CHECK_CUDA(cudaMemcpy2D(host_sum + done,
                              size_t(root_count) * sizeof(*host_sum), sums.ptr,
                              pitch, pitch, rows, cudaMemcpyDeviceToHost));
      done += count;
    }
    return nullptr;
  } catch (const std::bad_alloc &) {
    return "out of memory";
  }
}

// Preserve the original generic entry point for previously installed Python clients.
extern "C" const char *fk_states_host(
    unsigned prime, int roots, int first, int count, int components, int crossings,
    int rows, int workspace, int states, const int *descriptors, const int *shape,
    const unsigned *powers, unsigned long long *sum) {
  return fk_shared_states_host(prime, roots, first, count, components, crossings,
                               rows, workspace, states, descriptors, shape, powers, sum);
}
