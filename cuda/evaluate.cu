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
