#pragma once

#include "fk/fmpoly_class.hpp"
#include <map>
#include <tuple>

// A batch of FK states reduced in the ring of truncated x-series over
// Z[q,q^-1].
namespace fk {
class FlintFactorSweep {
public:
  struct Factor {
    int component, start, length;
    bool inverse;

    bool operator<(const Factor &other) const {
      return std::tie(component, start, length, inverse) <
             std::tie(other.component, other.start, other.length,
                      other.inverse);
    }
  };

  void add(const std::vector<Factor> &factors, const std::vector<int> &x,
           const QPolynomial &coefficient);
  using Rows = std::map<std::vector<int>, QPolynomial>;
  static void writeResult(Rows &rows, int degree, int components, const std::string &filename,
                          const std::vector<double> &offsets, double q_offset);
  void accumulate(Rows &result, int degree);

private:
  struct Node {
    size_t parent;
    Factor factor;
    Rows rows;
  };
  // The root has no remaining factors. Every parent precedes its children.
  std::vector<Node> nodes_{{0, {}, {}}};
  std::map<std::pair<size_t, Factor>, size_t> children_;
  static void apply(Rows &rows, const Factor &factor, int degree);
};
} // namespace fk
