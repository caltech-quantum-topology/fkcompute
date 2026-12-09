#pragma once

#include "fk/fmpz_wrapper.hpp"
#include <algorithm>
#include <cstdint>
#include <fstream>
#include <limits>
#include <stdexcept>
#include <vector>

namespace fk {
// Packed descriptors are replayed for every CRT prime. The sidecar contains
// exact global bounds and the origin needed to interpret these unshifted rows.
class CudaStateSpool {
  int degree_, components_, max_k_ = 0;
  int64_t low_ = 0, high_ = 0;
  std::vector<int> xmin_, xmax_;
  fmpz_wrapper bound_;

public:
  CudaStateSpool(int degree, int components)
      : degree_(degree), components_(components), xmin_(components, degree),
        xmax_(components, std::numeric_limits<int>::min()) {}

  void append(std::ostream &stream, std::vector<int32_t> &row) {
    const int *x = row.data() + 2;
    if (*std::max_element(x, x + components_) >= degree_)
      return;
    __int128 monomial = row[1], low = monomial, high = monomial;
    std::vector<int64_t> extent(components_);
    fmpz_wrapper weight(1), multiplier;
    int width = 0;
    for (size_t i = 2 + components_; i < row.size(); i += 6) {
      int c = row[i];
      int64_t n = row[i + 1], k = row[i + 2], length = std::max(0, row[i + 3]);
      int64_t start = row[i + 4], cap = int64_t(degree_) - 1 - x[c];
      if (k < 0 || (n >= 0 && k > n))
        return;
      if (n < 0) {
        int64_t shift = n * k - k * (k - 1) / 2;
        monomial += shift;
        low += shift;
        high += shift;
        if (k % 2)
          row[0] = -row[0];
        n = -n + k - 1;
      }
      if (n > INT32_MAX)
        throw std::range_error("CUDA indexing capacity exceeded");
      k = std::min(k, n - k);
      row[i + 1] = n;
      row[i + 2] = k;
      row[i + 3] = length;
      width = std::max(width, int(k));
      high += k * (n - k);
      fmpz_bin_uiui(multiplier.val, n, k);
      fmpz_mul(weight.val, weight.val, multiplier.val);
      if (length) {
        bool inverse = row[i + 5];
        int64_t used = inverse ? cap : std::min(cap, length);
        extent[c] = inverse ? cap : std::min(cap, extent[c] + length);
        low += __int128(used) * std::min<int64_t>(0, start);
        high += __int128(used) * std::max<int64_t>(0, start + length - 1);
        if (inverse) {
          fmpz_bin_uiui(multiplier.val, length + cap, cap);
          fmpz_mul(weight.val, weight.val, multiplier.val);
        } else {
          fmpz_mul_2exp(weight.val, weight.val, length);
        }
      }
    }
    if (low < INT32_MIN || high > INT32_MAX)
      throw std::range_error("CUDA indexing capacity exceeded");
    low_ = std::min(low_, int64_t(low));
    high_ = std::max(high_, int64_t(high));
    max_k_ = std::max(max_k_, width);
    fmpz_addmul_ui(bound_.val, weight.val, 2);
    for (int c = 0; c < components_; ++c) {
      xmin_[c] = std::min(xmin_[c], x[c]);
      xmax_[c] = std::max(
          xmax_[c],
          int(std::min<int64_t>(degree_ - 1, x[c] + extent[c] + (c == 0))));
    }
    row[1] = uint32_t(monomial) & INT32_MAX;
    stream.write(reinterpret_cast<const char *>(row.data()),
                 row.size() * sizeof(row[0]));
  }
  void finish(const std::string &path, const std::vector<double> &offsets,
              double q) const {
    std::ofstream meta;
    meta.exceptions(std::ios::failbit | std::ios::badbit);
    meta.open(path + ".meta");
    char *hex = fmpz_get_str(nullptr, 16, bound_.val);
    meta << low_ << ' ' << high_ << ' ' << max_k_ << ' ' << hex << '\n';
    flint_free(hex);
    for (int v : xmin_)
      meta << v << ' ';
    meta << '\n';
    for (int v : xmax_)
      meta << v << ' ';
    meta << '\n' << q;
    for (double v : offsets)
      meta << ' ' << v;
    meta << '\n';
    meta.close();
  }
};
} // namespace fk
