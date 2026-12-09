// One lane per (angle assignment, root). Adjacent lanes read adjacent roots.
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

// Each lane evaluates a state at one root. The component vectors and the
// Gaussian-binomial work array are disjoint for every lane.
__global__ void evaluate_states(unsigned p, unsigned mask, int first, int count,
                                int components, int crossings, int rows,
                                int workspace, const int *states,
                                const int *shape, const unsigned *powers,
                                unsigned *scratch, unsigned long long *sum) {
  int lane = blockIdx.x * blockDim.x + threadIdx.x;
  if (lane >= count)
    return;
  unsigned root = first + lane;
  const int *state =
      states + size_t(blockIdx.y) * (2 + components + 6 * crossings);
  const int *shift = state + 2;
  const int *factors = shift + components;
  unsigned *vectors = scratch + (size_t(blockIdx.y) * count + lane) * workspace;
  unsigned scalar = powers[(root * state[1]) & mask];
  if (state[0] < 0)
    scalar = p - scalar;
  int end = 0;
  for (int c = 0; c < components; ++c) {
    vectors[end] = 1;
    for (int j = 1; j < shape[c]; ++j)
      vectors[end + j] = 0;
    end += shape[c];
  }
  unsigned *bin = vectors + end;
  for (int f = 0; f < crossings; ++f) {
    const int *v = factors + 6 * f;
    int c = v[0], n = v[1], k = v[2], length = v[3], start = v[4];
    if (k > 0) {
      bin[0] = 1;
      for (int j = 1; j <= k; ++j)
        bin[j] = 0;
      for (int i = 1; i <= n; ++i)
        for (int j = min(i, k); j > 0; --j)
          bin[j] = (bin[j] +
                    uint64_t(powers[(root * (i - j)) & mask]) * bin[j - 1]) %
                   p;
      scalar = uint64_t(scalar) * bin[k] % p;
    }
    unsigned *poly = vectors + shape[components + c];
    int cap = shape[c] - 1 - shift[c];
    for (int j = 0; j < length; ++j) {
      unsigned a = powers[(root * (unsigned(start) + j)) & mask];
      if (v[5]) {
        for (int x = 1; x <= cap; ++x)
          poly[x] = (poly[x] + uint64_t(a) * poly[x - 1]) % p;
      } else {
        for (int x = cap; x > 0; --x)
          poly[x] = (poly[x] + uint64_t(p - a) * poly[x - 1]) % p;
      }
    }
  }
  for (int row = 0; row < rows; ++row) {
    unsigned value = scalar;
    int index = row;
    for (int c = components - 1; c >= 0 && value; --c) {
      int x = index % shape[c] - shift[c];
      index /= shape[c];
      value =
          x < 0 ? 0 : uint64_t(value) * vectors[shape[components + c] + x] % p;
    }
    if (value)
      atomicAdd(sum + size_t(row) * count + lane, (unsigned long long)value);
  }
}

extern "C" const char *fk_states_host(unsigned prime, int roots, int first,
                                      int count, int components, int crossings,
                                      int rows, int workspace, int batch,
                                      const int *states, const int *shape,
                                      const unsigned *powers,
                                      unsigned long long *sum) {
  DeviceBuffer<int> descriptors, sizes;
  DeviceBuffer<unsigned> table, scratch;
  DeviceBuffer<unsigned long long> result;
  size_t bytes = size_t(batch) * (2 + components + 6 * crossings) * sizeof(int);
  size_t output = size_t(rows) * count * sizeof(*sum);
  CHECK_CUDA(cudaMalloc(&descriptors.ptr, bytes));
  CHECK_CUDA(
      cudaMemcpy(descriptors.ptr, states, bytes, cudaMemcpyHostToDevice));
  CHECK_CUDA(cudaMalloc(&sizes.ptr, 2 * components * sizeof(int)));
  CHECK_CUDA(cudaMemcpy(sizes.ptr, shape, 2 * components * sizeof(int),
                        cudaMemcpyHostToDevice));
  CHECK_CUDA(cudaMalloc(&table.ptr, roots * sizeof(unsigned)));
  CHECK_CUDA(cudaMemcpy(table.ptr, powers, roots * sizeof(unsigned),
                        cudaMemcpyHostToDevice));
  CHECK_CUDA(cudaMalloc(&scratch.ptr,
                        size_t(batch) * count * workspace * sizeof(unsigned)));
  CHECK_CUDA(cudaMalloc(&result.ptr, output));
  CHECK_CUDA(cudaMemset(result.ptr, 0, output));
  evaluate_states<<<dim3((count + 63) / 64, batch), 64>>>(
      prime, roots - 1, first, count, components, crossings, rows, workspace,
      descriptors.ptr, sizes.ptr, table.ptr, scratch.ptr, result.ptr);
  CHECK_CUDA(cudaGetLastError());
  CHECK_CUDA(cudaMemcpy(sum, result.ptr, output, cudaMemcpyDeviceToHost));
  return nullptr;
}
