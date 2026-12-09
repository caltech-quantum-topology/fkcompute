#include "fk/qpolynomial.hpp"
#include <algorithm>
#include <flint/fmpz.h>
#include <iostream>
#include <sstream>

QPolynomial::QPolynomial() : minPower(0) { fmpz_poly_init(poly); }

QPolynomial::QPolynomial(const std::vector<int> &coeffs, int minQPower)
    : minPower(minQPower) {
  fmpz_poly_init(poly);
  setFromCoefficients(coeffs, minQPower);
}

QPolynomial::QPolynomial(const QPolynomial &other) : minPower(other.minPower) {
  fmpz_poly_init(poly);
  fmpz_poly_set(poly, other.poly);
}

QPolynomial &QPolynomial::operator=(const QPolynomial &other) {
  if (this != &other) {
    fmpz_poly_set(poly, other.poly);
    minPower = other.minPower;
  }
  return *this;
}

QPolynomial::~QPolynomial() { fmpz_poly_clear(poly); }

int QPolynomial::getCoefficient(int power) const {
  int index = power - minPower;
  if (index < 0 || index >= fmpz_poly_length(poly)) {
    return 0;
  }

  fmpz_t coeff;
  fmpz_init(coeff);
  fmpz_poly_get_coeff_fmpz(coeff, poly, index);
  int result = fmpz_get_si(coeff);
  fmpz_clear(coeff);
  return result;
}

void QPolynomial::setCoefficient(int power, int coeff) {
  if (coeff == 0) {
    // If setting to zero and polynomial is empty, just return
    if (fmpz_poly_is_zero(poly))
      return;

    int index = power - minPower;
    if (index >= 0 && index < fmpz_poly_length(poly)) {
      fmpz_poly_set_coeff_si(poly, index, 0);
    }
    return;
  }

  // If polynomial is currently zero, initialize with this power
  if (fmpz_poly_is_zero(poly)) {
    minPower = power;
    fmpz_poly_set_coeff_si(poly, 0, coeff);
    return;
  }

  int index = power - minPower;

  if (index < 0) {
    // Need to shift polynomial to accommodate negative index
    int shift = -index;
    fmpz_poly_t temp;
    fmpz_poly_init(temp);

    // Create polynomial with leading zeros
    fmpz_poly_fit_length(temp, fmpz_poly_length(poly) + shift);

    // Copy existing coefficients shifted right
    for (slong i = 0; i < fmpz_poly_length(poly); i++) {
      fmpz_t coeff_val;
      fmpz_init(coeff_val);
      fmpz_poly_get_coeff_fmpz(coeff_val, poly, i);
      fmpz_poly_set_coeff_fmpz(temp, i + shift, coeff_val);
      fmpz_clear(coeff_val);
    }

    // Set the new coefficient
    fmpz_poly_set_coeff_si(temp, 0, coeff);

    fmpz_poly_swap(poly, temp);
    fmpz_poly_clear(temp);

    minPower = power;
  } else {
    fmpz_poly_set_coeff_si(poly, index, coeff);
  }
}

void QPolynomial::addToCoefficient(int power, int coeff) {
  if (coeff == 0)
    return;

  int currentCoeff = getCoefficient(power);
  setCoefficient(power, currentCoeff + coeff);
}

// Internal methods for arbitrary precision (used by FMPoly)

void QPolynomial::getCoefficientFmpz(fmpz_t coeff, int power) const {
  int index = power - minPower;
  if (index < 0 || index >= fmpz_poly_length(poly)) {
    fmpz_zero(coeff);
    return;
  }

  fmpz_poly_get_coeff_fmpz(coeff, poly, index);
}

void QPolynomial::setCoefficientFmpz(int power, const fmpz_t coeff) {
  if (fmpz_is_zero(coeff)) {
    // If setting to zero and polynomial is empty, just return
    if (fmpz_poly_is_zero(poly))
      return;

    int index = power - minPower;
    if (index >= 0 && index < fmpz_poly_length(poly)) {
      fmpz_poly_set_coeff_fmpz(poly, index, coeff);
    }
    return;
  }

  // If polynomial is currently zero, initialize with this power
  if (fmpz_poly_is_zero(poly)) {
    minPower = power;
    fmpz_poly_set_coeff_fmpz(poly, 0, coeff);
    return;
  }

  int index = power - minPower;

  if (index < 0) {
    // Need to shift polynomial to accommodate negative index
    int shift = -index;
    fmpz_poly_t temp;
    fmpz_poly_init(temp);

    // Create polynomial with leading zeros
    fmpz_poly_fit_length(temp, fmpz_poly_length(poly) + shift);

    // Copy existing coefficients shifted right
    for (slong i = 0; i < fmpz_poly_length(poly); i++) {
      fmpz_t coeff_val;
      fmpz_init(coeff_val);
      fmpz_poly_get_coeff_fmpz(coeff_val, poly, i);
      fmpz_poly_set_coeff_fmpz(temp, i + shift, coeff_val);
      fmpz_clear(coeff_val);
    }

    // Set the new coefficient
    fmpz_poly_set_coeff_fmpz(temp, 0, coeff);

    fmpz_poly_swap(poly, temp);
    fmpz_poly_clear(temp);

    minPower = power;
  } else {
    fmpz_poly_set_coeff_fmpz(poly, index, coeff);
  }
}

void QPolynomial::addToCoefficientFmpz(int power, const fmpz_t coeff) {
  if (fmpz_is_zero(coeff))
    return;

  fmpz_t currentCoeff;
  fmpz_init(currentCoeff);
  getCoefficientFmpz(currentCoeff, power);
  fmpz_add(currentCoeff, currentCoeff, coeff);
  setCoefficientFmpz(power, currentCoeff);
  fmpz_clear(currentCoeff);
}


void QPolynomial::setFromCoefficients(const std::vector<int> &coeffs,
                                      int minQPower) {
  fmpz_poly_zero(poly);
  minPower = minQPower;

  for (size_t i = 0; i < coeffs.size(); i++) {
    if (coeffs[i] != 0) {
      fmpz_poly_set_coeff_si(poly, i, coeffs[i]);
    }
  }
}

int QPolynomial::getMinPower() const {
  if (isZero())
    return 0;

  slong length = fmpz_poly_length(poly);
  for (slong i = 0; i < length; i++) {
    fmpz_t coeff;
    fmpz_init(coeff);
    fmpz_poly_get_coeff_fmpz(coeff, poly, i);
    if (!fmpz_is_zero(coeff)) {
      fmpz_clear(coeff);
      return minPower + i;
    }
    fmpz_clear(coeff);
  }
  return minPower;
}

int QPolynomial::getMaxPower() const {
  if (isZero())
    return minPower - 1;

  slong degree = fmpz_poly_degree(poly);
  return minPower + degree;
}

int QPolynomial::getDegree() const {
  if (isZero())
    return -1;
  return fmpz_poly_degree(poly);
}

bool QPolynomial::isZero() const { return fmpz_poly_is_zero(poly); }

void QPolynomial::clear() {
  fmpz_poly_zero(poly);
  minPower = 0;
}

int QPolynomial::evaluate(int q) const {
  if (isZero())
    return 0;

  fmpz_t q_fmpz, result;
  fmpz_init(q_fmpz);
  fmpz_init(result);

  fmpz_set_si(q_fmpz, q);
  fmpz_poly_evaluate_fmpz(result, poly, q_fmpz);

  if (minPower != 0) {
    fmpz_t q_power;
    fmpz_init(q_power);
    fmpz_pow_ui(q_power, q_fmpz, abs(minPower));

    if (minPower > 0) {
      fmpz_mul(result, result, q_power);
    } else {
      fmpz_divexact(result, result, q_power);
    }

    fmpz_clear(q_power);
  }

  int ret = fmpz_get_si(result);
  fmpz_clear(q_fmpz);
  fmpz_clear(result);
  return ret;
}

void QPolynomial::print() const {
  if (isZero()) {
    std::cout << "0" << std::endl;
    return;
  }

  bool first = true;
  slong length = fmpz_poly_length(poly);

  for (slong i = length - 1; i >= 0; i--) {
    fmpz_t coeff;
    fmpz_init(coeff);
    fmpz_poly_get_coeff_fmpz(coeff, poly, i);

    if (!fmpz_is_zero(coeff)) {
      int power = minPower + i;
      int sgn = fmpz_sgn(coeff);

      // Print sign
      if (!first && sgn > 0)
        std::cout << " + ";
      else if (sgn < 0)
        std::cout << " - ";

      // Get absolute value
      fmpz_t absCoeff;
      fmpz_init(absCoeff);
      fmpz_abs(absCoeff, coeff);

      // Print coefficient if not 1 or if constant term
      bool coeffIsOne = fmpz_is_one(absCoeff);
      if (!coeffIsOne || power == 0) {
        char* coeffStr = fmpz_get_str(NULL, 10, absCoeff);
        std::cout << coeffStr;
        flint_free(coeffStr);
      }

      // Print variable
      if (power != 0) {
        std::cout << "q";
        if (power != 1) {
          std::cout << "^" << power;
        }
      }

      first = false;
      fmpz_clear(absCoeff);
    }
    fmpz_clear(coeff);
  }

  std::cout << std::endl;
}

std::vector<int> QPolynomial::getCoefficients() const {
  std::vector<int> result;

  // Length of the underlying FLINT polynomial: highest internal index + 1
  slong length = fmpz_poly_length(poly);

  // Reserve to avoid reallocations
  result.reserve(static_cast<std::size_t>(length));

  // For each internal index i, read the coefficient of q^(minPower + i)
  for (slong i = 0; i < length; ++i) {
    fmpz_t coeff;
    fmpz_init(coeff);

    // Get coefficient of q^i in the FLINT polynomial
    fmpz_poly_get_coeff_fmpz(coeff, poly, i);

    // Convert to a plain int and append
    result.push_back(fmpz_get_si(coeff));

    fmpz_clear(coeff);
  }

  // Semantics: result[i] is the coefficient of q^(minPower + i)
  // (call getMinPower() if you need to know which exponent result[0]
  // corresponds to)
  return result;
}

int QPolynomial::nTerms() const {
  if (isZero())
    return 0;

  int count = 0;
  slong length = fmpz_poly_length(poly);

  for (slong i = 0; i < length; ++i) {
    fmpz_t coeff;
    fmpz_init(coeff);
    fmpz_poly_get_coeff_fmpz(coeff, poly, i);

    if (!fmpz_is_zero(coeff)) {
      ++count;
    }

    fmpz_clear(coeff);
  }

  return count;
}

void QPolynomial::addShifted(const QPolynomial &source, int shift, bool subtract) {
  if (source.isZero())
    return;
  if (this == &source && shift != 0) {
    QPolynomial copy(source);
    addShifted(copy, shift, subtract);
    return;
  }
  const int origin = source.minPower + shift;
  if (isZero()) {
    minPower = origin;
    if (subtract)
      fmpz_poly_neg(poly, source.poly);
    else
      fmpz_poly_set(poly, source.poly);
    return;
  }
  if (origin < minPower) {
    fmpz_poly_shift_left(poly, poly, minPower - origin);
    minPower = origin;
  }
  auto combine = subtract ? fmpz_poly_sub : fmpz_poly_add;
  if (origin == minPower) {
    combine(poly, poly, source.poly);
  } else {
    fmpz_poly_t aligned;
    fmpz_poly_init(aligned);
    fmpz_poly_shift_left(aligned, source.poly, origin - minPower);
    combine(poly, poly, aligned);
    fmpz_poly_clear(aligned);
  }
}

QPolynomial &QPolynomial::operator+=(const QPolynomial &other) {
  addShifted(other, 0);
  return *this;
}

QPolynomial &QPolynomial::operator-=(const QPolynomial &other) {
  addShifted(other, 0, true);
  return *this;
}

QPolynomial &QPolynomial::operator*=(const QPolynomial &other) {
  if (this->isZero() || other.isZero()) {
    this->clear();
    return *this;
  }

  fmpz_poly_mul(this->poly, this->poly, other.poly);
  this->minPower += other.minPower;

  return *this;
}

QPolynomial operator+(const QPolynomial &lhs, const QPolynomial &rhs) {
  QPolynomial result = lhs;
  result += rhs;
  return result;
}

QPolynomial operator-(const QPolynomial &lhs, const QPolynomial &rhs) {
  QPolynomial result = lhs;
  result -= rhs;
  return result;
}

QPolynomial operator*(const QPolynomial &lhs, const QPolynomial &rhs) {
  QPolynomial result = lhs;
  result *= rhs;
  return result;
}