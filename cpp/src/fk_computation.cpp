#include "fk/fk_computation.hpp"
#if POLYNOMIAL_TYPE == 1
#include "fk/flint_factor_sweep.hpp"
#endif
#include "fk/linalg.hpp"
#include "fk/qalg_links.hpp"
#include "fk/string_to_int.hpp"
#include "graph_search.h"
#include "cuda_state_spool.hpp"

#include <algorithm>
#include <cmath>
#include <fstream>
#include <iostream>
#include <iterator>
#include <list>
#include <cstdint>
#include <limits>
#include <mutex>
#include <set>
#include <shared_mutex>
#include <sstream>
#include <stack>
#include <stdexcept>
#include <vector>

#ifdef _OPENMP
#include <omp.h>
#endif

namespace fk {
// FKConfiguration implementation
bool FKConfiguration::isValid() const {
  if (degree <= 0 || components <= 0 || crossings < 0 || prefactors < 0) {
    return false;
  }

  if (crossing_matrices.size() != static_cast<size_t>(crossings) ||
      crossing_relation_types.size() != static_cast<size_t>(crossings) ||
      top_crossing_components.size() != static_cast<size_t>(crossings) ||
      bottom_crossing_components.size() != static_cast<size_t>(crossings)) {
    return false;
  }

  if (closed_strand_components.size() != static_cast<size_t>(prefactors)) {
    return false;
  }

  return true;
}

void FKConfiguration::clear() {
  degree = components = writhe = prefactors = crossings = 0;
  closed_strand_components.clear();
  crossing_matrices.clear();
  crossing_relation_types.clear();
  top_crossing_components.clear();
  bottom_crossing_components.clear();
  criteria.clear();
  inequalities.clear();
  variable_assignments.clear();
}

// FKInputParser implementation
FKConfiguration FKInputParser::parseFromFile(const std::string &filename) {
  FKConfiguration config;
  std::ifstream infile(filename + ".csv");

  if (!infile.is_open()) {
    throw std::runtime_error("Unable to open file '" + filename + ".csv'");
  }

  std::string line;

  // Parse degree
  if (!std::getline(infile, line)) {
    throw std::runtime_error("Cannot read degree from file");
  }
  auto parts = splitLine(line);
  if (parts.empty()) {
    throw std::runtime_error("Invalid degree line");
  }
  config.degree = parseInteger(parts[0]);

  // Parse components
  if (!std::getline(infile, line)) {
    throw std::runtime_error("Cannot read components from file");
  }
  parts = splitLine(line);
  if (parts.empty()) {
    throw std::runtime_error("Invalid components line");
  }
  config.components = parseInteger(parts[0]);

  // Parse writhe
  if (!std::getline(infile, line)) {
    throw std::runtime_error("Cannot read writhe from file");
  }
  parts = splitLine(line);
  if (parts.empty()) {
    throw std::runtime_error("Invalid writhe line");
  }
  config.writhe = parseInteger(parts[0]);

  // Parse crossing data
  if (!std::getline(infile, line)) {
    throw std::runtime_error("Cannot read crossing data from file");
  }
  parts = splitLine(line);
  int height = 0;
  for (size_t i = 0; i + 1 < parts.size(); i += 2) {
    int c = parseInteger(parts[i]);
    int relation_type = parseInteger(parts[i + 1]);

    config.crossing_matrices.push_back(
        {{height, c - 1}, {height, c}, {height + 1, c - 1}, {height + 1, c}});
    config.crossing_relation_types.push_back(relation_type);
    height++;
  }
  config.crossings = config.crossing_relation_types.size();

  // Parse closed strand components
  if (!std::getline(infile, line)) {
    throw std::runtime_error("Cannot read closed strand components from file");
  }
  parts = splitLine(line);
  for (const auto &part : parts) {
    if (!part.empty()) {
      config.closed_strand_components.push_back(parseInteger(part));
    }
  }

  config.prefactors = config.closed_strand_components.size();

  // Parse crossing components
  if (!std::getline(infile, line)) {
    throw std::runtime_error("Cannot read crossing components from file");
  }
  parts = splitLine(line);
  for (size_t i = 0; i + 1 < parts.size(); i += 2) {
    config.top_crossing_components.push_back(parseInteger(parts[i]));
    config.bottom_crossing_components.push_back(parseInteger(parts[i + 1]));
  }

  // Parse remaining sections
  int stage = 0;
  while (std::getline(infile, line)) {
    if (line.empty())
      continue;

    if (line[0] == '/') {
      stage++;
      continue;
    }

    parts = splitLine(line);
    if (parts.empty())
      continue;

    if (stage == 0) {
      // Criteria section
      std::vector<double> criteria_row;
      for (const auto &part : parts) {
        if (!part.empty()) {
          criteria_row.push_back(parseDouble(part));
        }
      }
      config.criteria.push_back(criteria_row);
    } else if (stage == 1) {
      // Inequalities section
      std::vector<double> inequality_row;
      for (const auto &part : parts) {
        if (!part.empty()) {
          inequality_row.push_back(parseDouble(part));
        }
      }
      config.inequalities.push_back(inequality_row);
    } else if (stage == 2) {
      // Variable assignments section
      static int extension_index = 0;
      if (config.variable_assignments.empty()) {
        config.variable_assignments.resize(
            config.crossings + 1,
            std::vector<std::vector<int>>(config.prefactors + 1));
      }

      for (const auto &part : parts) {
        if (!part.empty()) {
          int row = extension_index % (config.crossings + 1);
          int col = extension_index / (config.crossings + 1);
          config.variable_assignments[row][col].push_back(parseInteger(part));
        }
      }
      extension_index++;
    }
  }

  if (!config.isValid()) {
    throw std::runtime_error("Parsed configuration is invalid");
  }

  return config;
}

int FKInputParser::parseInteger(const std::string &str) {
  return parseStringToInteger(str);
}

double FKInputParser::parseDouble(const std::string &str) {
  return parseStringToDouble(str);
}

std::vector<std::string> FKInputParser::splitLine(const std::string &line,
                                                  char delimiter) {
  std::vector<std::string> parts;
  std::stringstream ss(line);
  std::string part;

  while (std::getline(ss, part, delimiter)) {
    parts.push_back(part);
  }

  return parts;
}

// FKComputationEngine implementation
FKComputationEngine::FKComputationEngine(const FKConfiguration &config)
    : config_(config), result_(config.components, config.degree) {
  numerical_assignments_.resize(config_.crossings + 1,
                                std::vector<int>(config_.prefactors + 1));
}


void FKComputationEngine::computeForAngles(const std::vector<int> &angles, std::ostream *states, bool binary_states) {
  processAngles(angles, states, nullptr, binary_states);
}

#if POLYNOMIAL_TYPE == 1
void FKComputationEngine::computeBatch(const std::vector<std::vector<int>> &points,
                                       size_t begin, size_t end) {
  accumulateBatch(points, begin, end);
  getResult(); // Also update references returned before this public call.
}

void FKComputationEngine::accumulateBatch(const std::vector<std::vector<int>> &points,
                                          size_t begin, size_t end) {
  FlintFactorSweep sweep;
  for (size_t i = begin; i < end; ++i)
    processAngles(points[i], nullptr, &sweep);
  sweep.accumulate(pending_rows_, config_.degree);
}
#endif

void FKComputationEngine::processAngles(const std::vector<int> &angles, std::ostream *states,
                                        FlintFactorSweep *sweep, bool binary_states, CudaStateSpool *spool) {
  computeNumericalAssignments(angles);
  //
  // Calculate power accumulators
  // Writhe is the writhe of the link.
  // Prefactors is sum_{closed_strands} sign(strand_closure)*1/2
  double q_power_accumulator_double =
      (config_.writhe / 2. - config_.prefactors) / 2.0;

  std::vector<double> x_power_accumulator_double(config_.components, 0);
  int initial_coefficient = 1;

  // Apply prefactor adjustments
  for (int i = 0; i < config_.prefactors; i++) {
    q_power_accumulator_double -= numerical_assignments_[0][i + 1];
    x_power_accumulator_double[config_.closed_strand_components[i]] -= 0.5;
  }
  // q_power_accumulator_double -= config_.writhe/4.0;
  x_power_accumulator_double[0] -= 0.5;

  // Apply crossing adjustments
  for (int crossing_index = 0; crossing_index < config_.crossings;
       crossing_index++) {
    const auto &crossing_matrix = config_.crossing_matrices[crossing_index];

    int param_i =
        numerical_assignments_[crossing_matrix[0][0]][crossing_matrix[0][1]];
    int param_j =
        numerical_assignments_[crossing_matrix[1][0]][crossing_matrix[1][1]];
    int param_ip =
        numerical_assignments_[crossing_matrix[2][0]][crossing_matrix[2][1]];
    int param_jp =
        numerical_assignments_[crossing_matrix[3][0]][crossing_matrix[3][1]];

    int top_component = config_.top_crossing_components[crossing_index];
    int bottom_component = config_.bottom_crossing_components[crossing_index];
    int relation_type = config_.crossing_relation_types[crossing_index];

    if (relation_type == 1 || relation_type == 2) {
      q_power_accumulator_double +=
          (param_j + param_jp + 0.5) / 2.0 + param_j * param_jp;
      x_power_accumulator_double[top_component] +=
          ((param_j + param_ip + 1) / 4.0);
      x_power_accumulator_double[bottom_component] +=
          ((3 * param_jp - param_i + 1) / 4.0);
    } else if (relation_type == 3 || relation_type == 4) {
      // Canonical contribution from R-matrix
      q_power_accumulator_double +=
          -(param_i + param_ip + 0.5) / 2.0 - param_i * param_ip;
      x_power_accumulator_double[top_component] +=
          -((3 * param_ip - param_j + 1) / 4.0);
      x_power_accumulator_double[bottom_component] +=
          -((param_jp + param_i + 1) / 4.0);

      // Contribution from q binomial reversal
      q_power_accumulator_double += -param_ip * (param_j - param_ip);

      // Contribution from q-pochhammer x-variable reversal
      if (((param_j - param_ip) % 2 == 0 && relation_type == 3) ||
          ((param_j - param_ip) % 2 == 1 && relation_type == 4)) {
        initial_coefficient *= -1;
      }
      x_power_accumulator_double[top_component] += -(param_j - param_ip);
      q_power_accumulator_double +=
          -param_i * (param_j - param_ip) -
          (param_j - param_ip) * (param_j - param_ip + 1) / 2.0;
    }
  }

  // Capture fractional x-power offset (constant across all points) on first call
  if (x_fractional_powers_.empty()) {
    x_fractional_powers_.resize(config_.components);
    for (int n = 0; n < config_.components; n++) {
      x_fractional_powers_[n] =
          x_power_accumulator_double[n] -
          std::floor(x_power_accumulator_double[n]);
    }
  }

  // Capture fractional q-power offset (constant across all points) on first call
  if (!q_fractional_power_set_) {
    q_fractional_power_ =
        q_power_accumulator_double - std::floor(q_power_accumulator_double);
    q_fractional_power_set_ = true;
  }

  // Convert to integer power accumulators
  int q_power_accumulator =
      static_cast<int>(std::floor(q_power_accumulator_double));
  std::vector<int> x_power_accumulator(config_.components);

  for (int n = 0; n < config_.components; n++) {
    x_power_accumulator[n] =
        static_cast<int>(std::floor(x_power_accumulator_double[n]));
  }

  if (states) {
    std::vector<int32_t> descriptor;
    if (spool) descriptor.reserve(2 + config_.components + 6 * config_.crossings);
    auto write = [&](int32_t value, bool first = false) {
      if (spool) descriptor.push_back(value);
      else if (binary_states)
        states->write(reinterpret_cast<const char *>(&value), sizeof(value));
      else {
        if (!first) *states << ' ';
        *states << value;
      }
    };
    write(initial_coefficient, true);
    write(q_power_accumulator);
    for (int x : x_power_accumulator) write(x);
    for (int i = 0; i < config_.crossings; ++i) {
      auto f = crossing(i);
      for (int v : {f.component, f.upper, f.lower, f.length, f.start, int(f.inverse)})
        write(v);
    }
    if (spool) spool->append(*states, descriptor);
    else if (!binary_states) *states << '\n';
    return;
  }

#if POLYNOMIAL_TYPE == 1
  if (sweep) {
    // Every remaining factor has nonnegative x powers in its own component.
    if (std::any_of(x_power_accumulator.begin(), x_power_accumulator.end(),
                    [&](int x) { return x >= config_.degree; }))
      return;

    QPolynomial coefficient({initial_coefficient}, q_power_accumulator);
    std::vector<FlintFactorSweep::Factor> factors;
    for (int i = 0; i < config_.crossings; ++i) {
      const auto f = crossing(i);
      if (!f.inverse && f.length < 0)
        return;
      if (f.lower != 0) {
        coefficient *= cachedQBinomial(f.upper, f.lower);
        if (coefficient.isZero())
          return;
      }
      if (f.length > 0 && x_power_accumulator[f.component] < config_.degree - 1)
        factors.push_back({f.component, f.start, f.length, f.inverse});
    }
    sweep->add(factors, x_power_accumulator, coefficient);
    return;
  }
#endif
  // Accumulate result
  PolynomialType poly(config_.components, 0);
  poly.setCoefficient(q_power_accumulator, x_power_accumulator,
                      initial_coefficient);
  auto max_x_degrees = x_power_accumulator;
  for (int &power : max_x_degrees) power = config_.degree - power;
  poly *= *crossingFactor(max_x_degrees);
  result_ += poly;
}

void FKComputationEngine::computeNumericalAssignments(
    const std::vector<int> &angles) {
  // assume numerical_assignments_ is already sized correctly in ctor/reset
  for (int i = 0; i < config_.crossings + 1; i++) {
    for (int j = 0; j < config_.prefactors + 1; j++) {
      numerical_assignments_[i][j] =
          computeDotProduct(config_.variable_assignments[i][j], angles);
    }
  }
}

FKComputationEngine::Factor FKComputationEngine::crossing(int index) const {
  const auto &matrix = config_.crossing_matrices[index];
  auto value = [&](int n) { return numerical_assignments_[matrix[n][0]][matrix[n][1]]; };
  int i = value(0), j = value(1), ip = value(2), jp = value(3);
  int top = config_.top_crossing_components[index], bottom = config_.bottom_crossing_components[index];
  switch (config_.crossing_relation_types[index]) {
    case 1: return {bottom, i, i-jp, i-jp, j+1, false};
    case 2: return {bottom, i, jp, jp-i, j-jp+i+1, true};
    case 3: return {top, j, ip, ip-j, i-ip+j+1, true};
    case 4: return {top, j, j-ip, j-ip, i+1, false};
    default: throw std::runtime_error("Invalid crossing relation");
  }
}

std::shared_ptr<const PolynomialType>
FKComputationEngine::crossingFactor(const std::vector<int> &max_x_degrees) {

  // Create cache key
  CrossingFactorKey cache_key{numerical_assignments_, max_x_degrees};

  // Check cache (read lock); hits share the cached polynomial, no copy
  {
    std::shared_lock<std::shared_mutex> lock(crossing_factor_mutex_);
    auto it = crossing_factor_cache_.find(cache_key);
    if (it != crossing_factor_cache_.end()) {
      return it->second;  // Cache hit
    }
  }

  PolynomialType result(config_.components, 0);
  result.setCoefficient(0, std::vector<int>(config_.components, 0), 1);

  // Single pass: process each crossing once with both binomial and Pochhammer
  for (int crossing_index = 0; crossing_index < config_.crossings;
       ++crossing_index) {
    auto f = crossing(crossing_index);
    auto poch = f.inverse
        ? inverse_qpochhammer_xq_q(f.length, f.start, max_x_degrees[f.component])
        : qpochhammer_xq_q(f.length, f.start);
    PolynomialType factor(poch, config_.components, f.component);
    factor = factor * QBinomial(f.upper, f.lower);
    result *= factor;
    result = result.truncate(max_x_degrees);
  }

  auto shared_result =
      std::make_shared<const PolynomialType>(std::move(result));

  // Store in cache (write lock) with size limit
  {
    std::unique_lock<std::shared_mutex> lock(crossing_factor_mutex_);

    // Limit cache size to prevent unbounded memory growth for large degrees.
    // If the cache is full, clear it (simple eviction strategy); shared_ptr
    // keeps any factor still in use alive.
    const size_t MAX_CACHE_SIZE = 1000;
    if (crossing_factor_cache_.size() >= MAX_CACHE_SIZE) {
      crossing_factor_cache_.clear();
    }

    crossing_factor_cache_.insert({cache_key, shared_result});
  }

  return shared_result;
}

const PolynomialType &FKComputationEngine::getResult() const {
#if POLYNOMIAL_TYPE == 1
  if (!pending_rows_.empty()) {
    result_.addRows(pending_rows_);
    pending_rows_.clear();
  }
#endif
  return result_;
}

void FKComputationEngine::reset() {
#if POLYNOMIAL_TYPE == 1
  pending_rows_.clear();
#endif
  result_ = PolynomialType(config_.components, config_.degree);
  x_fractional_powers_.clear();
  q_fractional_power_ = 0.0;
  q_fractional_power_set_ = false;
  for (auto &row : numerical_assignments_) {
    std::fill(row.begin(), row.end(), 0);
  }

  // Clear the crossingFactor cache
  {
    std::unique_lock<std::shared_mutex> lock(crossing_factor_mutex_);
    crossing_factor_cache_.clear();
  }
}

// FKResultWriter implementation
void FKResultWriter::writeToJson(const PolynomialType &result,
                                 const std::string &filename,
                                 const std::vector<double> &overall_x_powers,
                                 double overall_q_power) {
  if (overall_x_powers.empty()) {
    result.exportToJson(filename);
  } else {
    result.exportToJson(filename, overall_x_powers, overall_q_power);
  }
}

void FKResultWriter::writeToText(const PolynomialType &result,
                                 const std::string &filename) {
  std::ofstream outfile(filename + ".txt");
  if (!outfile.is_open()) {
    throw std::runtime_error("Cannot open output file: " + filename + ".txt");
  }

  outfile << "FK Computation Result\n";
  outfile << "====================\n\n";

  // Redirect cout to capture print output
  std::streambuf *orig = std::cout.rdbuf();
  std::cout.rdbuf(outfile.rdbuf());

  result.print(50); // Print up to 50 terms

  std::cout.rdbuf(orig);
  outfile.close();
}

// FKComputation implementation
void FKComputation::compute(const std::string &input_filename,
                            const std::string &output_filename, int num_threads,
                            bool export_states, bool binary_states) {
  compute(parser_.parseFromFile(input_filename), output_filename, num_threads,
          export_states, binary_states);
}

void FKComputation::compute(const FKConfiguration &config,
                            const std::string &output_filename, int num_threads,
                            bool export_states, bool binary_states) {
  computeImpl(config, output_filename, num_threads, export_states, binary_states, false);
}

void FKComputation::exportCudaPlan(const std::string &input_filename,
                                   const std::string &output_filename, int num_threads) {
  computeImpl(parser_.parseFromFile(input_filename), output_filename, num_threads,
              true, true, true);
}

void FKComputation::computeImpl(const FKConfiguration &config,
                                const std::string &output_filename, int num_threads,
                                bool export_states, bool binary_states, bool normalized) {
  if (!config.isValid()) {
    throw std::runtime_error("Invalid configuration provided");
  }

  if (num_threads < 1) {
    throw std::runtime_error("Number of threads must be at least 1");
  }

  config_ = config;
  std::cout << "Computing to degree: " << config_.degree << std::endl;
  initializeEngine(num_threads);

  // Find valid criteria
  ValidatedCriteria valid_criteria = findValidCriteria();
  if (!valid_criteria.is_valid) {
    throw std::runtime_error("No valid criteria found");
  }

  CudaStateSpool spool(config.degree, config.components);
  std::ofstream out;
  if (export_states) {
    out.exceptions(std::ios::badbit | std::ios::failbit);
    out.open(output_filename, std::ios::binary);
    out << config.degree << ' ' << config.components << ' ' << config.crossings << '\n';
  }

  std::vector<std::vector<int>> points;
  auto evaluate_chunk = [&]() {
#if POLYNOMIAL_TYPE == 1
    const size_t batch_size = std::clamp<size_t>(points.size() / (num_threads == 1 ? 1 : size_t(num_threads) * 4), 1, 256);
#else
    const size_t batch_size = 1;
#endif
#ifdef _OPENMP
#pragma omp parallel for schedule(dynamic) num_threads(num_threads)
#endif
    for (size_t begin = 0; begin < points.size(); begin += batch_size) {
#ifdef _OPENMP
      int thread_id = omp_get_thread_num();
#else
      int thread_id = 0;
#endif
#if POLYNOMIAL_TYPE == 1
      engines_[thread_id]->accumulateBatch(points, begin, std::min(begin + batch_size, points.size()));
#else
      engines_[thread_id]->computeForAngles(points[begin]);
#endif
    }
    points.clear();
  };
  size_t total = 0;
  const size_t chunk_size = size_t(num_threads) * (num_threads == 1 ? 256 : 1024);
  auto emit = [&](const std::vector<int> &point) {
    ++total;
    if (export_states) {
      engines_[0]->processAngles(point, &out, nullptr, binary_states, normalized ? &spool : nullptr);
    } else {
      points.push_back(point);
      if (points.size() == chunk_size) evaluate_chunk();
    }
  };
#if POLYNOMIAL_TYPE == 1
  enumerateFlintPoints(valid_criteria, emit);
#else
  for (const auto &assignment : assignVariables(valid_criteria))
    for (const auto &point : enumeratePoints(assignment)) emit(point);
#endif
  std::cout << "Total points: " << total << std::endl;
  if (export_states) {
    if (normalized) {
      spool.finish(output_filename, engines_[0]->getXFractionalPowers(), engines_[0]->getQFractionalPower());
    } else if (binary_states) {
      // Native-endian rows of int32 followed by the q and x offsets as doubles.
      double q = engines_[0]->getQFractionalPower();
      out.write(reinterpret_cast<const char *>(&q), sizeof(q));
      for (double x : engines_[0]->getXFractionalPowers())
        out.write(reinterpret_cast<const char *>(&x), sizeof(x));
    } else {
      out << "offsets " << engines_[0]->getQFractionalPower();
      for (double x : engines_[0]->getXFractionalPowers()) out << ' ' << x;
      out << '\n';
    }
    out.close();
    return;
  }
  if (!points.empty()) evaluate_chunk();
  // Combine results and perform final computations
  int num_engines = engines_.size();
#if POLYNOMIAL_TYPE != 1
  PolynomialType result(config_.components, 0);
  for (int engine_idx = 0; engine_idx < num_engines; ++engine_idx) {
    result += engines_[engine_idx]->getResult();
  }

  PolynomialType offset(config_.components, 0);
  std::vector<int> xPowers(config_.components, 0);
  offset.setCoefficient(0, xPowers, -1);
  xPowers[0] += 1;
  offset.setCoefficient(0, xPowers, 1);
  result *= offset;
  result = result.truncate(config_.degree - 1);
#endif
  // engine_[0] may have processed no points under dynamic OpenMP scheduling,
  // so scan all engines for the first one that captured fractional powers.
  std::vector<double> overall_x_powers;
  double overall_q_power = 0.0;
  for (int engine_idx = 0; engine_idx < num_engines; ++engine_idx) {
    const auto &powers = engines_[engine_idx]->getXFractionalPowers();
    if (!powers.empty()) {
      overall_x_powers = powers;
      overall_q_power = engines_[engine_idx]->getQFractionalPower();
      break;
    }
  }
#if POLYNOMIAL_TYPE == 1
  // Keep the first worker's partial result observable through getLastResult().
  FlintFactorSweep::Rows rows = engines_.front()->pending_rows_;
  for (int i = 1; i < num_engines; ++i) {
    auto &partial = engines_[i]->pending_rows_;
    rows.merge(partial);
    for (const auto &[x, q] : partial)
      rows[x] += q;
  }
  FlintFactorSweep::writeResult(rows, config_.degree, config_.components,
                                output_filename, overall_x_powers, overall_q_power);
#else
  writer_.writeToJson(result, output_filename, overall_x_powers, overall_q_power);
#endif
}

const PolynomialType &FKComputation::getLastResult() const {
  if (engines_.empty()) {
    throw std::runtime_error("No computation has been performed yet");
  }
  return engines_[0]->getResult();
}

void FKComputation::initializeEngine(int num_threads) {
  engines_.clear();
  engines_.reserve(num_threads);

  for (int i = 0; i < num_threads; ++i) {
    engines_.push_back(std::make_unique<FKComputationEngine>(config_));
  }
}

// Pooling functionality implementations (moved from
// solution_pool_1a_double_links.cpp)

bool FKComputation::satisfiesConstraints(
    const std::vector<int> &point,
    const std::vector<std::vector<double>> &constraints) {
  for (const auto &constraint : constraints) {
    int acc = static_cast<int>(constraint[0]);
    for (size_t j = 0; j < point.size(); j++) {
      acc += point[j] * static_cast<int>(constraint[1 + j]);
    }
    if (acc < 0) {
      return false;
    }
  }
  return true;
}

std::vector<std::vector<int>>
FKComputation::enumeratePoints(const AssignmentResult &assignment) {

  if (assignment.bounds.empty()) {
    // Base case: check constraints and add point if valid
    if (satisfiesConstraints(assignment.point,
                             *assignment.supporting_inequalities) &&
        satisfiesConstraints(assignment.point, *assignment.criteria)) {
      return {assignment.point};
    }
    return {};
  }

  // Convert bounds list to vector for easier iteration
  std::vector<std::array<int, 2>> bounds_vec(assignment.bounds.begin(),
                                             assignment.bounds.end());

  // Calculate upper bound for first variable to determine parallelization range
  int first_index = bounds_vec[0][0];
  int first_inequality = bounds_vec[0][1];
  int first_upper =
      static_cast<int>((*assignment.supporting_inequalities)[first_inequality][0]);
  for (size_t i = 0; i < assignment.point.size(); i++) {
    if (static_cast<int>(i) != first_index) {
      first_upper +=
          static_cast<int>(
              (*assignment.supporting_inequalities)[first_inequality][1 + i]) *
          assignment.point[i];
    }
  }
  first_upper /= -static_cast<int>(
      (*assignment.supporting_inequalities)[first_inequality][1 + first_index]);

  // Parallel region: process each value of the first variable in parallel
  std::vector<std::vector<int>> valid_points;

#ifdef _OPENMP
  std::mutex points_mutex;

#pragma omp parallel for schedule(dynamic)
  for (int first_value = 0; first_value <= first_upper; ++first_value) {
    std::vector<std::vector<int>> local_points = enumeratePointsFromValue(
        assignment, bounds_vec, first_value, first_index);

    // Combine local results into global result
    std::lock_guard<std::mutex> lock(points_mutex);
    valid_points.insert(valid_points.end(), local_points.begin(),
                        local_points.end());
  }
#else
  // Sequential fallback
  for (int first_value = 0; first_value <= first_upper; ++first_value) {
    std::vector<std::vector<int>> local_points = enumeratePointsFromValue(
        assignment, bounds_vec, first_value, first_index);
    valid_points.insert(valid_points.end(), local_points.begin(),
                        local_points.end());
  }
#endif

  return valid_points;
}

std::vector<std::vector<int>> FKComputation::enumeratePointsFromValue(
    const AssignmentResult &assignment,
    const std::vector<std::array<int, 2>> &bounds_vec, int first_value,
    int first_index) {

  std::vector<std::vector<int>> local_points;

  // Stack to manage iteration state
  struct IterationFrame {
    std::vector<int> point;
    size_t bound_index;
    int current_value;
    int upper_bound;
  };

  std::stack<IterationFrame> stack;

  // Initialize first frame with the given first_value
  IterationFrame initial_frame;
  initial_frame.point = assignment.point;
  initial_frame.point[first_index] = first_value;
  initial_frame.bound_index =
      1; // Start from second variable since first is set
  initial_frame.current_value = 0;

  // If there's only one variable, check and return
  if (bounds_vec.size() == 1) {
    if (satisfiesConstraints(initial_frame.point,
                             *assignment.supporting_inequalities) &&
        satisfiesConstraints(initial_frame.point, *assignment.criteria)) {
      local_points.push_back(initial_frame.point);
    }
    return local_points;
  }

  // Calculate upper bound for second variable
  int second_index = bounds_vec[1][0];
  int second_inequality = bounds_vec[1][1];
  int second_upper = static_cast<int>(
      (*assignment.supporting_inequalities)[second_inequality][0]);
  for (size_t i = 0; i < initial_frame.point.size(); i++) {
    if (static_cast<int>(i) != second_index) {
      second_upper +=
          static_cast<int>(
              (*assignment.supporting_inequalities)[second_inequality][1 + i]) *
          initial_frame.point[i];
    }
  }
  second_upper /= -static_cast<int>(
      (*assignment.supporting_inequalities)[second_inequality][1 + second_index]);
  initial_frame.upper_bound = second_upper;

  stack.push(initial_frame);

  while (!stack.empty()) {
    IterationFrame &current = stack.top();

    if (current.current_value > current.upper_bound) {
      stack.pop();
      continue;
    }

    // Set current variable value
    current.point[bounds_vec[current.bound_index][0]] = current.current_value;

    if (current.bound_index == bounds_vec.size() - 1) {
      // Last variable - check constraints and add point if valid
      if (satisfiesConstraints(current.point,
                               *assignment.supporting_inequalities) &&
          satisfiesConstraints(current.point, *assignment.criteria)) {
        local_points.push_back(current.point);
      }
      current.current_value++;
    } else {
      // More variables to process
      IterationFrame next_frame;
      next_frame.point = current.point;
      next_frame.bound_index = current.bound_index + 1;
      next_frame.current_value = 0;

      // Calculate upper bound for next variable
      int next_index = bounds_vec[next_frame.bound_index][0];
      int next_inequality = bounds_vec[next_frame.bound_index][1];
      int next_upper = static_cast<int>(
          (*assignment.supporting_inequalities)[next_inequality][0]);
      for (size_t i = 0; i < next_frame.point.size(); i++) {
        if (static_cast<int>(i) != next_index) {
          next_upper +=
              static_cast<int>(
                  (*assignment.supporting_inequalities)[next_inequality][1 + i]) *
              next_frame.point[i];
        }
      }
      next_upper /= -static_cast<int>(
          (*assignment.supporting_inequalities)[next_inequality][1 + next_index]);
      next_frame.upper_bound = next_upper;

      current.current_value++;
      stack.push(next_frame);
    }
  }

  return local_points;
}



#if POLYNOMIAL_TYPE == 1
void FKComputation::enumerateFlintPoints(
    const ValidatedCriteria &validated,
    const std::function<void(const std::vector<int> &)> &emit) {
  // Keep the established variable order and its finite bounds. Additionally
  // project every leaf inequality onto each prefix: once all later positive
  // coefficients have been assigned, setting the remaining variables to zero
  // gives an upper bound on the row for *every* possible completion.
  std::vector<int> order;
  for (const auto &bound : validated.first_bounds)
    order.push_back(bound[0] - 1);
  for (const auto &bound : validated.additional_bounds)
    order.push_back(bound[0]);

  struct Projection {
    int constant;
    int slope;
    std::vector<std::pair<int, int>> prefix;
  };
  std::vector<std::vector<Projection>> checks(order.size());
  auto project = [&](const std::vector<double> &row) {
    // Match the serialized integer lattice predicate in satisfiesConstraints,
    // including its conversion of fractional entries on derived criteria.
    int last_positive = -1;
    for (size_t i = 0; i < order.size(); ++i)
      if (static_cast<int>(row[order[i] + 1]) > 0)
        last_positive = static_cast<int>(i);
    std::vector<std::pair<int, int>> prefix;
    for (size_t i = 0; i < order.size(); ++i) {
      int slope = static_cast<int>(row[order[i] + 1]);
      if (static_cast<int>(i) >= last_positive && (slope != 0 || i == 0))
        checks[i].push_back({static_cast<int>(row[0]), slope, prefix});
      if (slope)
        prefix.emplace_back(order[i], slope);
    }
  };
  for (const auto &row : validated.criteria)
    project(row);
  for (const auto &row : config_.inequalities)
    project(row);
  if (config_.criteria != validated.criteria)
    for (const auto &row : config_.criteria)
      project(row);

  const auto first = convertBoundsToVector(validated.first_bounds);
  auto budgets = validated.degrees;
  auto point = validated.initial_point;
  auto visit = [&](auto &self, size_t depth) -> void {
    if (depth == order.size()) {
      emit(point);
      return;
    }
    int64_t lower = 0;
    int64_t upper = std::numeric_limits<int64_t>::max();
    if (depth < first.size())
      upper = calculateMaxValue(validated.criteria, budgets, first[depth]);
    for (const auto &row : checks[depth]) {
      int64_t available = row.constant;
      for (auto [variable, coeff] : row.prefix)
        available += int64_t(point[variable]) * coeff;
      if (row.slope < 0) {
        if (available < 0)
          return;
        upper = std::min(upper, available / -int64_t(row.slope));
      } else if (available < 0) {
        if (row.slope == 0)
          return;
        lower = std::max(lower, (-available + row.slope - 1) / row.slope);
      }
    }
    if (upper == std::numeric_limits<int64_t>::max())
      throw std::runtime_error("Missing finite lattice bound");
    for (int64_t value = lower; value <= upper; ++value) {
      point[order[depth]] = static_cast<int>(value);
      if (depth < first.size()) {
        const auto [column, row] = first[depth];
        const double saved = budgets[row];
        budgets[row] = saved + value * validated.criteria[row][column];
        self(self, depth + 1);
        budgets[row] = saved;
      } else {
        self(self, depth + 1);
      }
    }
  };
  visit(visit, 0);
}
#endif

std::vector<FKComputation::AssignmentResult>
FKComputation::assignVariables(const ValidatedCriteria &valid_criteria) {

  std::vector<AssignmentResult> assignments;

  if (valid_criteria.first_bounds.empty()) {
    return {createSingleAssignment(valid_criteria)};
  }

  const auto bounds_vector = convertBoundsToVector(valid_criteria.first_bounds);

  // Iterative DFS without a visited set. The assignment state tree has no
  // cycles (current_var_index only increases), so tracking visited nodes is
  // unnecessary and would waste O(total_states) memory.
  std::stack<VariableAssignmentState> stack;
  stack.push(createInitialAssignmentState(valid_criteria, bounds_vector));

  while (!stack.empty()) {
    auto current_state = std::move(stack.top());
    stack.pop();

    if (isStateExhausted(current_state)) {
      continue;
    }

    for (int value = current_state.current_value;
         value <= current_state.max_value; ++value) {
      auto state_copy = current_state;
      state_copy.current_value = value;

      processCurrentVariable(state_copy, bounds_vector);
      auto updated_degrees =
          calculateUpdatedDegrees(state_copy, bounds_vector);

      if (!isLastVariable(state_copy, bounds_vector)) {
        stack.push(
            createNextState(state_copy, std::move(updated_degrees), bounds_vector));
      } else {
        assignments.push_back(createAssignmentResult(state_copy));
      }
    }
  }

  return assignments;
}

FKComputation::AssignmentResult
FKComputation::createSingleAssignment(const ValidatedCriteria &valid_criteria) {
  AssignmentResult result;
  result.criteria = std::make_shared<const std::vector<std::vector<double>>>(valid_criteria.criteria);
  result.bounds = valid_criteria.additional_bounds;
  result.supporting_inequalities = std::make_shared<const std::vector<std::vector<double>>>(config_.inequalities);
  result.point = valid_criteria.initial_point;
  return result;
}

std::vector<std::array<int, 2>> FKComputation::convertBoundsToVector(
    const std::list<std::array<int, 2>> &bounds) {
  return std::vector<std::array<int, 2>>(bounds.begin(), bounds.end());
}

FKComputation::VariableAssignmentState
FKComputation::createInitialAssignmentState(
    const ValidatedCriteria &valid_criteria,
    const std::vector<std::array<int, 2>> &bounds_vector) {

  VariableAssignmentState initial_state;
  initial_state.new_criteria = std::make_shared<const std::vector<std::vector<double>>>(valid_criteria.criteria);
  initial_state.degrees = std::make_shared<const std::vector<double>>(valid_criteria.degrees);
  initial_state.criteria = std::make_shared<const std::vector<std::vector<double>>>(valid_criteria.criteria);
  initial_state.bounds = valid_criteria.additional_bounds;
  auto all_original = config_.inequalities;
  all_original.insert(all_original.end(), config_.criteria.begin(),
                      config_.criteria.end());
  initial_state.supporting_inequalities = std::make_shared<const std::vector<std::vector<double>>>(all_original);
  initial_state.point = valid_criteria.initial_point;
  initial_state.current_var_index = 0;
  initial_state.current_value = 0;
  initial_state.max_value = calculateMaxValue(
      valid_criteria.criteria, valid_criteria.degrees, bounds_vector[0]);

  return initial_state;
}


int FKComputation::calculateMaxValue(
    const std::vector<std::vector<double>> &criteria,
    const std::vector<double> &degrees, const std::array<int, 2> &bound) {
  const int var_index = bound[0];
  const int constraint_index = bound[1];
  const double slope = -criteria[constraint_index][var_index];
  return static_cast<int>(degrees[constraint_index] / slope);
}

bool FKComputation::isStateExhausted(const VariableAssignmentState &state) {
  return state.current_value > state.max_value;
}

void FKComputation::processCurrentVariable(
    VariableAssignmentState &state,
    const std::vector<std::array<int, 2>> &bounds_vector) {
  const int var_index = bounds_vector[state.current_var_index][0];
  state.point[var_index - 1] = state.current_value;
}

std::vector<double> FKComputation::calculateUpdatedDegrees(
    const VariableAssignmentState &state,
    const std::vector<std::array<int, 2>> &bounds_vector) {
  const int var_index = bounds_vector[state.current_var_index][0];
  const int constraint_index = bounds_vector[state.current_var_index][1];
  const double slope = -(*state.new_criteria)[constraint_index][var_index];

  auto updated_degrees = *state.degrees;
  updated_degrees[constraint_index] =
      (*state.degrees)[constraint_index] - state.current_value * slope;

  return updated_degrees;
}

bool FKComputation::isLastVariable(
    const VariableAssignmentState &state,
    const std::vector<std::array<int, 2>> &bounds_vector) {
  return state.current_var_index == bounds_vector.size() - 1;
}

FKComputation::AssignmentResult
FKComputation::createAssignmentResult(const VariableAssignmentState &state) {
  AssignmentResult result;
  result.criteria = state.criteria;
  result.bounds = state.bounds;
  result.supporting_inequalities = state.supporting_inequalities;
  result.point = state.point;
  return result;
}

FKComputation::VariableAssignmentState FKComputation::createNextState(
    const VariableAssignmentState &current_state,
    std::vector<double> &&updated_degrees,
    const std::vector<std::array<int, 2>> &bounds_vector) {
  VariableAssignmentState next_state;
  next_state.new_criteria = current_state.new_criteria;
  next_state.degrees = std::make_shared<const std::vector<double>>(std::move(updated_degrees));
  next_state.criteria = current_state.criteria;
  next_state.bounds = current_state.bounds;
  next_state.supporting_inequalities = current_state.supporting_inequalities;
  next_state.point = current_state.point;
  next_state.current_var_index = current_state.current_var_index + 1;
  next_state.current_value = 0;
  next_state.max_value =
      calculateMaxValue(*next_state.new_criteria, *next_state.degrees,
                        bounds_vector[next_state.current_var_index]);

  return next_state;
}

FKComputation::BoundedVariables FKComputation::identifyBoundedVariables(
    const std::vector<std::vector<double>> &inequalities, int size) {
  BoundedVariables result;
  result.bounded_v.resize(size - 1, 0);
  result.bounded_count = 0;

  int mains = inequalities.size();
  for (int i = 0; i < mains; i++) {
    bool condition = true;
    std::vector<bool> locally_bounded(size - 1, false);

    for (int k = 1; k < size; k++) {
      if (inequalities[i][k] > 0) {
        condition = false;
        break;
      } else if (inequalities[i][k] < 0) {
        locally_bounded[k - 1] = true;
      }
    }

    if (condition) {
      for (int v = 0; v < size - 1; v++) {
        if (locally_bounded[v] && !result.bounded_v[v]) {
          result.bounded_v[v] = true;
          result.first.push_back({v + 1, i});
          result.bounded_count++;
        }
      }
    }
  }

  return result;
}

std::list<std::array<int, 2>> FKComputation::findAdditionalBounds(
    std::vector<int> &bounded_v, int &bounded_count, int size,
    const std::vector<std::vector<double>> &supporting_inequalities) {

  std::list<std::array<int, 2>> bounds;
  int support = supporting_inequalities.size();

  int index = 0;
  while (index < size - 1) {
    if (!bounded_v[index]) {
      for (int l = 0; l < support; l++) {
        if (supporting_inequalities[l][1 + index] < 0) {
          bool useful = true;
          for (int n = 0; n < size - 1; n++) {
            if (n != index && supporting_inequalities[l][1 + n] > 0 &&
                !bounded_v[n]) {
              useful = false;
              break;
            }
          }
          if (useful) {
            bounds.push_back({index, l});
            bounded_v[index] = true;
            bounded_count++;
            if (bounded_count == size - 1) {
              return bounds;
            }
            index = -1;
            break;
          }
        }
      }
    }
    index++;
  }
  return bounds;
}

std::vector<double> FKComputation::extractDegrees(
    const std::vector<std::vector<double>> &inequalities) {
  std::vector<double> degrees;
  for (const auto &x : inequalities) {
    degrees.push_back(x[0]);
  }
  return degrees;
}

bool FKComputation::validCriteria(
    const std::vector<std::vector<double>> &criteria,
    const std::vector<std::vector<double>> &supporting_inequalities, int size) {
  auto bounded_info = identifyBoundedVariables(criteria, size);
  if (bounded_info.bounded_count == 0) {
    return false; // Not valid - no bounded variables
  }

  if (bounded_info.bounded_count == size - 1) {
    return true; // We have enough bounded variables
  }

  // Try to find additional bounds
  auto additional_bounds =
      findAdditionalBounds(bounded_info.bounded_v, bounded_info.bounded_count,
                           size, supporting_inequalities);
  return (bounded_info.bounded_count ==
          size - 1); // Valid if we now have enough
}

FKComputation::ValidatedCriteria FKComputation::findValidCriteria() {
  if (config_.criteria.empty()) {
    return ValidatedCriteria();
  }

  const int variable_count = config_.criteria[0].size();

  // Try initial criteria first (fast path)
  auto initial_result = tryInitialCriteria(variable_count);
  if (initial_result.is_valid) {
    return initial_result;
  }

  // Search for valid criteria using breadth-first exploration
  return searchForValidCriteria(variable_count);
}

FKComputation::ValidatedCriteria
FKComputation::tryInitialCriteria(int variable_count) {
  if (validCriteria(config_.criteria, config_.inequalities, variable_count)) {
    return buildValidatedCriteriaFromValid(config_.criteria, variable_count);
  }
  return ValidatedCriteria();
}

FKComputation::ValidatedCriteria FKComputation::buildValidatedCriteriaFromValid(
    const std::vector<std::vector<double>> &criteria, int variable_count) {
  ValidatedCriteria result;
  const auto bounded_info = identifyBoundedVariables(criteria, variable_count);

  result.criteria = criteria;
  result.degrees = extractDegrees(criteria);
  result.first_bounds = bounded_info.first;
  result.initial_point = std::vector<int>(variable_count - 1, 0);
  result.is_valid = true;

  // Find additional bounds if needed
  if (bounded_info.bounded_count < variable_count - 1) {
    auto all_original = config_.inequalities;
    all_original.insert(all_original.end(), config_.criteria.begin(),
                        config_.criteria.end());

    auto bounded_v_copy = bounded_info.bounded_v;
    auto bounded_count_copy = bounded_info.bounded_count;
    result.additional_bounds = findAdditionalBounds(
        bounded_v_copy, bounded_count_copy, variable_count, all_original);
  }

  return result;
}

FKComputation::ValidatedCriteria
FKComputation::searchForValidCriteria(int variable_count) {
  using CriteriaNode = std::vector<std::vector<double>>;

  // Set to track visited criteria combinations
  std::set<CriteriaNode> visited;

  // Configure BFS search
  graph_search::BreadthFirstSearch<CriteriaNode>::Config bfs_config;

  bfs_config.is_valid_goal = [this,
                              variable_count](const CriteriaNode &criteria) {
    return validCriteria(criteria, combineInequalitiesAndCriteria(),
                         variable_count);
  };

  bfs_config.get_neighbors =
      [this, variable_count](const CriteriaNode &current_criteria) {
        return generateCriteriaNeighbors(current_criteria, variable_count);
      };

  bfs_config.has_been_visited = [&visited](const CriteriaNode &criteria) {
    return visited.find(criteria) != visited.end();
  };

  bfs_config.mark_visited = [&visited](const CriteriaNode &criteria) {
    visited.insert(criteria);
  };

  graph_search::BreadthFirstSearch<CriteriaNode> bfs_search(bfs_config);

  auto result = bfs_search.search(config_.criteria);
  if (result.has_value()) {
    return buildValidatedCriteriaFromValid(result.value(), variable_count);
  }

  return ValidatedCriteria();
}

std::vector<std::vector<std::vector<double>>>
FKComputation::generateCriteriaNeighbors(
    const std::vector<std::vector<double>> &current_criteria,
    int /* variable_count */) {
  std::vector<std::vector<std::vector<double>>> neighbors;

  const int criterion_count = config_.criteria.size();
  const auto combined_inequalities = combineInequalitiesAndCriteria();

  for (int criterion_index = 0; criterion_index < criterion_count;
       ++criterion_index) {
    for (const auto &inequality : combined_inequalities) {
      if (shouldExploreCombination(current_criteria, inequality,
                                   criterion_index)) {
        const auto new_criteria = createCombinedCriteria(
            current_criteria, inequality, criterion_index);
        neighbors.push_back(new_criteria);
      }
    }
  }

  return neighbors;
}

std::vector<std::vector<double>>
FKComputation::combineInequalitiesAndCriteria() const {
  std::vector<std::vector<double>> combined = config_.inequalities;
  combined.insert(combined.end(), config_.criteria.begin(),
                  config_.criteria.end());
  return combined;
}

bool FKComputation::isPotentiallyBeneficial(
    const std::vector<double> &criterion,
    const std::vector<double> &inequality) const {
  // Check if this combination could be beneficial (has opposing signs)
  for (size_t var_index = 1; var_index < criterion.size(); ++var_index) {
    if (criterion[var_index] > 0 && inequality[var_index] < 0) {
      return true;
    }
  }
  return false;
}

std::vector<std::vector<double>> FKComputation::createCombinedCriteria(
    const std::vector<std::vector<double>> &base_criteria,
    const std::vector<double> &inequality, int criterion_index) const {

  auto combined_criteria = base_criteria;
  for (size_t var_index = 0; var_index < inequality.size(); ++var_index) {
    combined_criteria[criterion_index][var_index] +=
        inequality[var_index] * COMBINATION_FACTOR;
  }

  return combined_criteria;
}

bool FKComputation::shouldExploreCombination(
    const std::vector<std::vector<double>> &current_criteria,
    const std::vector<double> &inequality, int criterion_index) const {

  // Check if this combination could be beneficial
  return isPotentiallyBeneficial(current_criteria[criterion_index], inequality);
}

} // namespace fk
