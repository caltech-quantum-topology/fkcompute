"""
Sign assignment feasibility checking for FK computation.

This module provides functions for validating sign assignments
against constraint relations during the Phase 1 inversion search.
"""

from typing import Dict, List, Optional

from ..domain.solver.assignment import symbolic_variable_assignment
from ..domain.solver.symbolic_constraints import process_assignment


def check_sign_assignment(degree: Optional[int], relations: List, braid_states, weight: Optional[int] = None) -> Optional[Dict]:
    """
    Check feasibility and boundedness of a sign assignment.

    Parameters
    ----------
    degree
        Optional truncation bound. Omit the bound to test all finite degree cutoffs.
    relations
        List of reduced constraint relations.
    braid_states
        BraidStates object with sign assignment.
    weight
        Optional weight bound for stratified computation. When provided, the
        key=-1 criterion (total signed strand weight) uses this bound instead
        of degree.

    Returns
    -------
    dict or None
        Dictionary with criteria, multi_var_inequalities, single_var_signs, and assignment if valid,
        None otherwise.
    """
    from ..solver.ilp import integral_bounded

    assignment = symbolic_variable_assignment(relations, braid_states)
    criteria, multi_var_inequalities, single_var_signs = process_assignment(assignment, braid_states, relations, weight=weight)
    degree_criteria = [value for key, value in criteria.items() if key >= 0]
    if weight is not None:
        multi_var_inequalities.append(weight - criteria[-1])
    if degree is not None:
        multi_var_inequalities.extend(degree - value for value in degree_criteria)
        degree_criteria = []
    if not integral_bounded(multi_var_inequalities, single_var_signs, degree_criteria=degree_criteria):
        return None
    return {
        "criteria": criteria,
        "multi_var_inequalities": multi_var_inequalities,
        "single_var_signs": single_var_signs,
        "assignment": assignment,
    }
