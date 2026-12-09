#include "fk/polynomial_config.hpp"
#if POLYNOMIAL_TYPE == 1
#include "fk/flint_factor_sweep.hpp"
#include <fstream>
#include <flint/fmpz.h>

namespace fk {
void FlintFactorSweep::add(const std::vector<Factor> &factors,
                           const std::vector<int> &x,
                           const QPolynomial &coefficient) {
  size_t node = 0;
  for (auto it = factors.rbegin(); it != factors.rend(); ++it) {
    auto [entry, inserted] = children_.try_emplace({node, *it}, nodes_.size());
    if (inserted)
      nodes_.push_back({node, *it, {}});
    node = entry->second;
  }
  nodes_[node].rows[x] += coefficient;
}

void FlintFactorSweep::apply(Rows &rows, const Factor &factor, int degree) {
  for (int j = 0; j < factor.length; ++j) {
    auto propagate = [&](const Rows::value_type &row) {
      if (row.first[factor.component] >= degree - 1 || row.second.isZero())
        return;
      auto next = row.first;
      ++next[factor.component];
      rows[next].addShifted(row.second, factor.start + j, !factor.inverse);
    };
    // Adding a unit vector strictly increases lexicographic order. Ascending
    // traversal propagates new terms of the geometric series; descending
    // traversal multiplies by the linear factor exactly once.
    if (factor.inverse) {
      for (auto it = rows.begin(); it != rows.end(); ++it)
        propagate(*it);
    } else {
      auto it = rows.end();
      while (it != rows.begin())
        propagate(*--it);
    }
  }
}

void FlintFactorSweep::accumulate(Rows &result, int degree) {
  for (size_t i = nodes_.size() - 1; i > 0; --i) {
    auto &node = nodes_[i];
    apply(node.rows, node.factor, degree);
    auto &parent = nodes_[node.parent].rows;
    // Transfer disjoint x rows without copying their FLINT coefficients.
    parent.merge(node.rows);
    for (const auto &[x, coefficient] : node.rows)
      parent[x] += coefficient;
    node.rows.clear();
  }
  auto &rows = nodes_.front().rows;
  result.merge(rows);
  for (const auto &[x, coefficient] : rows)
    result[x] += coefficient;
}

void FlintFactorSweep::writeResult(Rows &rows, int degree, int components,
                                   const std::string &filename,
                                   const std::vector<double> &offsets, double q_offset) {
  // Apply (x_0 - 1) in descending order so each original row is shifted once.
  for (auto it = rows.end(); it != rows.begin();) {
    auto &[x, q] = *--it;
    if (q.isZero())
      continue;
    if (x[0] < degree - 1) {
      auto next = x;
      ++next[0];
      rows[next] += q;
    }
    q.negate();
  }

  std::ofstream out;
  out.exceptions(std::ios::badbit | std::ios::failbit);
  out.open(filename + ".json");
  auto array = [&](const auto &values) {
    out << '[';
    for (size_t i = 0; i < values.size(); ++i)
      out << (i ? "," : "") << values[i];
    out << ']';
  };
  out << "{\"terms\":[";
  bool first = true;
  std::vector<char> decimal;
  for (const auto &[x, q] : rows) {
    if (q.isZero())
      continue;
    out << (first ? "" : ",") << "{\"x\":";
    first = false;
    array(x);
    out << ",\"q_terms\":[";
    const auto &poly = q.getFlintPoly();
    bool first_q = true;
    for (slong j = fmpz_poly_length(poly); j-- > 0;) {
      const fmpz *c = fmpz_poly_get_coeff_ptr(poly, j);
      if (fmpz_is_zero(c))
        continue;
      decimal.resize(fmpz_sizeinbase(c, 10) + 2);
      fmpz_get_str(decimal.data(), 10, c);
      out << (first_q ? "" : ",") << "{\"q\":" << q.getPowerOffset() + j
          << ",\"c\":\"" << decimal.data() << "\"}";
      first_q = false;
    }
    out << "]}";
  }
  out << "],\"metadata\":{\"num_x_variables\":" << components << ",\"max_x_degrees\":";
  array(std::vector<int>(components, degree - 1));
  if (!offsets.empty()) {
    out << ",\"overall_x_powers\":";
    array(offsets);
    out << ",\"overall_q_power\":" << q_offset;
  }
  out << ",\"storage_type\":\"flint\"}}";
  out.close();
}
} // namespace fk
#endif
