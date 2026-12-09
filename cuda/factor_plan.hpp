#pragma once

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>
#include <utility>
#include <vector>

namespace fk {
// Operations are consumed in postorder. A zero length inserts a state's
// scalar coefficient; a positive length finishes a Pochhammer factor.
struct FactorInstruction {
  int depth, length, start_or_state, inverse, low;
};
struct FactorGroup {
  int begin, end, representative;
};
struct FactorPlan {
  std::vector<FactorGroup> groups;
  std::vector<FactorInstruction> instructions;
  int max_depth = 0;
  int pivot = 0;
  std::uint64_t work = 0;
};

inline FactorPlan plan_factors(const int *states, int count, int components,
                               int crossings, const int *shape, int pivot,
                               int rows) {
  using Factor = std::array<int, 3>; // length, first q power, inverse
  struct Entry {
    int state, shift;
    std::vector<int> shifts;
    std::vector<std::array<int, 4>> common;
    std::vector<Factor> path;
  };
  std::vector<Entry> entries(count);
  const std::size_t stride = 2 + components + std::size_t(6) * crossings;
  for (int i = 0; i < count; ++i) {
    const int *shifts = states + i * stride + 2;
    auto &entry = entries[i];
    entry.state = i;
    entry.shift = shifts[pivot];
    for (int c = 0; c < components; ++c)
      if (c != pivot)
        entry.shifts.push_back(shifts[c]);
    for (int f = 0; f < crossings; ++f) {
      const int *v = shifts + components + 6 * f;
      int c = v[0];
      if (!v[3] || shifts[c] == shape[c] - 1)
        continue;
      if (c == pivot)
        entry.path.push_back({v[3], v[4], v[5]});
      else
        entry.common.push_back({c, v[3], v[4], v[5]});
    }
    // Scalar q-binomials stay with each leaf. The remaining factors commute.
    std::sort(entry.common.begin(), entry.common.end());
    std::sort(entry.path.begin(), entry.path.end());
  }
  std::sort(entries.begin(), entries.end(), [](const Entry &a, const Entry &b) {
    if (a.shifts != b.shifts)
      return a.shifts < b.shifts;
    if (a.common != b.common)
      return a.common < b.common;
    return a.path < b.path;
  });

  FactorPlan plan;
  plan.pivot = pivot;
  // Grouping on all other components preserves their separable products.
  // Limit each group so independent root lanes can run concurrently.
  for (int first = 0; first < count;) {
    const Entry &head = entries[first];
    int end = first + 1;
    while (end < count && end - first < 16 &&
           entries[end].shifts == head.shifts &&
           entries[end].common == head.common)
      ++end;
    // Estimate the modular row updates and output scatter for this group.
    plan.work += rows;
    const int *shift = states + head.state * stride + 2;
    for (const auto &factor : head.common) {
      int c = factor[0];
      plan.work += std::uint64_t(factor[1]) * (shape[c] - 1 - shift[c]);
    }
    int begin_op = static_cast<int>(plan.instructions.size());
    std::vector<Factor> path;
    std::vector<int> minima;
    auto close_to = [&](std::size_t depth) {
      while (path.size() > depth) {
        const Factor factor = path.back();
        int low = minima.back();
        plan.instructions.push_back({static_cast<int>(path.size()), factor[0],
                                     factor[1], factor[2], low});
        plan.work += std::uint64_t(factor[0]) * (shape[pivot] - 1 - low) +
                     (shape[pivot] - low);
        path.pop_back();
        minima.pop_back();
        if (!minima.empty())
          minima.back() = std::min(minima.back(), low);
      }
    };
    for (int i = first; i < end; ++i) {
      const auto &entry = entries[i];
      std::size_t shared = 0;
      while (shared < path.size() && shared < entry.path.size() &&
             path[shared] == entry.path[shared])
        ++shared;
      close_to(shared);
      path.insert(path.end(), entry.path.begin() + shared, entry.path.end());
      minima.resize(path.size(), shape[pivot]);
      if (!minima.empty())
        minima.back() = std::min(minima.back(), entry.shift);
      int depth = static_cast<int>(path.size());
      plan.max_depth = std::max(plan.max_depth, depth);
      plan.instructions.push_back({depth, 0, entry.state, 0, entry.shift});
    }
    close_to(0);
    plan.groups.push_back(
        {begin_op, static_cast<int>(plan.instructions.size()), head.state});
    first = end;
  }
  return plan;
}

inline FactorPlan select_factor_plan(const int *states, int count,
                                     int components, int crossings,
                                     const int *shape, int rows) {
  int first = std::max_element(shape, shape + components) - shape;
  auto best =
      plan_factors(states, count, components, crossings, shape, first, rows);
  for (int c = 0; c < components; ++c) {
    if (c == first || shape[c] == 1)
      continue;
    auto alternative =
        plan_factors(states, count, components, crossings, shape, c, rows);
    if (alternative.work < best.work)
      best = std::move(alternative);
  }
  return best;
}
} // namespace fk
