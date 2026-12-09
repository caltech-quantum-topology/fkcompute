#include "fk/polynomial_config.hpp"
#if POLYNOMIAL_TYPE == 1
#include "fk/flint_factor_sweep.hpp"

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
      auto term = multiplyByQPower(row.second, factor.start + j);
      if (factor.inverse)
        rows[next] += term;
      else
        rows[next] -= term;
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

void FlintFactorSweep::accumulate(FMPoly &result, int degree) {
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
  result.addRows(nodes_.front().rows);
}
} // namespace fk
#endif
