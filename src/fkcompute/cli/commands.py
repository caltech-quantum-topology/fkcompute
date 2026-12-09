"""
CLI commands for FK computation.

This module defines all CLI commands for the fk tool.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import List, Optional

import typer

from .app import app, template_app
from ..api.compute import fk
from ..infra.config import parse_int_list
from ..output.symbolic import print_symbolic_result, SYMPY_AVAILABLE

VALID_FORMATS = ("pretty", "inline", "latex", "mathematica")


# -------------------------------------------------------------------------
# Interactive mode command
# -------------------------------------------------------------------------
@app.command("interactive")
def interactive_command(
    enhanced: bool = typer.Option(False, "--enhanced", help="Use enhanced interactive wizard with progress tracking"),
    quick: bool = typer.Option(False, "--quick", help="Use quick interactive mode with minimal prompts"),
) -> None:
    """Interactive mode with guided prompts."""
    if quick:
        try:
            from ..interactive import run_quick_interactive
            run_quick_interactive()
        except ImportError as e:
            typer.echo(f"Quick interactive mode not available ({e}). Using basic mode.")
            handle_basic_interactive()
    else:
        handle_interactive()


# -------------------------------------------------------------------------
# Simple compute command
# -------------------------------------------------------------------------
@app.command("simple")
def simple_command(
    braid: str = typer.Argument(..., help='Braid word. Examples: "[1,-2,3]", "1,-2,3", or "1 -2 3"'),
    degree: int = typer.Argument(..., help="Computation degree"),
    symbolic: bool = typer.Option(False, "--symbolic", help="Print result in human-readable symbolic form using SymPy"),
    format_type: str = typer.Option(
        "pretty", "--format", "-f",
        help=f"Symbolic output format: {', '.join(VALID_FORMATS)}"
    ),
    weight: Optional[int] = typer.Option(None, "--weight", "-w", help="Weight parameter for stratified calculation"),
    backend: Optional[str] = typer.Option(None, "--backend", help="FK backend: auto (default), cpu, or cuda"),
    threads: Optional[int] = typer.Option(None, "--threads", "-t", help="Threads for the C++ FK computation"),
    max_workers: Optional[int] = typer.Option(None, "--workers", help="Parallel workers for the sign-assignment search"),
    name: Optional[str] = typer.Option(None, "--name", "-n", help="Name for the computation (used for saved files)"),
    save: bool = typer.Option(False, "--save", help="Save inversion/ILP/result files to the data directory"),
    save_dir: str = typer.Option("data", "--save-dir", help="Directory for saved files (with --save)"),
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Enable verbose logging"),
) -> None:
    """Simple FK computation with minimal options."""
    braid_list = parse_int_list(braid)
    if not braid_list:
        raise typer.BadParameter("Could not parse braid into a non-empty list of integers")

    _validate_format(format_type)

    # If --format is explicitly passed (not default), auto-enable symbolic
    if format_type != "pretty":
        symbolic = True

    kwargs = {
        "symbolic": symbolic,
        "weight": weight,
        "save_data": save,
        "save_dir": save_dir,
        "verbose": verbose,
    }
    if threads is not None:
        kwargs["threads"] = threads
    if backend is not None:
        kwargs["backend"] = backend
    if max_workers is not None:
        kwargs["max_workers"] = max_workers
    if name is not None:
        kwargs["name"] = name

    result = fk(braid_list, degree, **kwargs)
    _print_result(result, symbolic, format_type=format_type)


# -------------------------------------------------------------------------
# Print-as command
# -------------------------------------------------------------------------
@app.command("print-as")
def print_as_command(
    json_file: str = typer.Argument(..., help="Path to JSON file containing FK computation result"),
    format_type: str = typer.Option(
        "pretty", "--format", "-f",
        help=f"Output format: {', '.join(VALID_FORMATS)}"
    ),
) -> None:
    """Format and print FK computation result from JSON file in symbolic form.

    Takes a JSON file containing FK computation results (like those generated
    by running computation with save_data=true) and outputs the terms in the
    requested symbolic format.

    Example:
        fk print-as result.json --format latex
    """
    _validate_format(format_type)

    json_path = Path(json_file)
    if not json_path.exists():
        raise typer.BadParameter(f"File not found: {json_file}")

    try:
        with open(json_path, 'r') as f:
            result = json.load(f)
    except json.JSONDecodeError as e:
        raise typer.BadParameter(f"Invalid JSON file: {e}")
    except OSError as e:
        raise typer.BadParameter(f"Error reading file: {e}")

    # Validate that this looks like an FK result
    if "terms" not in result:
        raise typer.BadParameter("JSON file does not appear to contain FK computation results (missing 'terms' key)")

    if not SYMPY_AVAILABLE:
        typer.echo("Error: SymPy is required for symbolic output. Install with: pip install sympy", err=True)
        raise typer.Exit(1)

    print_symbolic_result(result, format_type=format_type, show_matrix=False)


# -------------------------------------------------------------------------
# Config file command
# -------------------------------------------------------------------------
@app.command("config")
def config_command(
    config_paths: List[str] = typer.Argument(..., help="Path(s) to JSON or YAML configuration file(s)")
) -> None:
    """FK computation from configuration file(s).

    Supports both single computation and batch processing of multiple braids.
    """
    if len(config_paths) == 1:
        result = fk(config_paths[0])
        _print_result(result, False)
        return

    typer.echo(f"\nProcessing {len(config_paths)} configuration files...\n")
    typer.echo("=" * 60)

    results = {}
    for i, config_path in enumerate(config_paths, 1):
        typer.echo(f"\n[{i}/{len(config_paths)}] Processing: {config_path}")
        typer.echo("-" * 60)

        try:
            result = fk(config_path)
            results[config_path] = result
            _print_result(result, False)
            typer.echo()

        except Exception as e:
            typer.echo(f"Error processing {config_path}: {e}", err=True)
            results[config_path] = {"error": str(e)}
            continue

    typer.echo("=" * 60)
    typer.echo(f"\nCompleted processing {len(config_paths)} configuration files.")

    successful = sum(1 for r in results.values() if "error" not in r)
    failed = len(results) - successful
    typer.echo(f"Successful: {successful}, Failed: {failed}")


# -------------------------------------------------------------------------
# Template create subcommand
# -------------------------------------------------------------------------
@template_app.command("create")
def template_create_command(
    output_path: str = typer.Argument(
        "fk_config.yaml",
        help="Output path for template file (default: fk_config.yaml)"
    ),
    overwrite: bool = typer.Option(False, "--overwrite", help="Overwrite existing file if it exists")
) -> None:
    """Create a blank YAML template configuration file."""
    output_file = Path(output_path)

    if output_file.exists() and not overwrite:
        typer.echo(f"Error: File '{output_path}' already exists. Use --overwrite to replace it.", err=True)
        raise typer.Exit(1)

    template_content = """# FK Computation Configuration Template
# This is a YAML configuration file for computing FK invariants

# Required: Braid word as a list of integers
braid: [1, -2, 1, -2]

# Required: Computation degree (positive integer)
degree: 15

# Optional: Name for this computation (used for output files if save_data is true)
# name: my_knot

# Optional: Inversion data
# inversion: {0: [1, 1, -1, 1, 1, 1, -1, 1]}

# Optional: Preset configuration (single thread, or parallel)
# preset: single thread

# Optional: Maximum number of worker processes for parallel computation
# max_workers: 4

# Optional: Number of threads for C++ computation
# threads: 1

# Optional: Enable verbose logging
# verbose: false

# Optional: Save computation data to files
# save_data: false

# Optional: Weight parameter for stratified calculation
# weight: 5
"""

    output_file.write_text(template_content)

    typer.echo(f"Template created: {output_path}")
    typer.echo("\nEdit the file to configure your computation, then run:")
    typer.echo(f"  fk config {output_path}")


# -------------------------------------------------------------------------
# Helper functions
# -------------------------------------------------------------------------
def _validate_format(format_type: str) -> None:
    if format_type not in VALID_FORMATS:
        raise typer.BadParameter(
            f"Invalid format '{format_type}'. Choose from: {', '.join(VALID_FORMATS)}"
        )


def _prompt_interactive() -> dict:
    """Prompt user for parameters in interactive mode."""
    print("\n" + "=" * 60)
    print("FK Computation - Interactive Mode")
    print("=" * 60 + "\n")

    print("Enter braid word:")
    print("  Examples: [1,-2,3], 1,-2,3, or 1 -2 3")
    braid_input = input("Braid: ").strip()
    if not braid_input:
        raise ValueError("Braid cannot be empty")

    print("\nEnter computation degree:")
    print("  (positive integer)")
    while True:
        degree_input = input("Degree: ").strip()
        try:
            degree = int(degree_input)
            if degree > 0:
                break
            print("  Error: Degree must be a positive integer")
        except ValueError:
            print("  Error: Please enter a valid integer")

    print("\nEnter number of threads (optional):")
    print("  (press Enter for default)")
    threads_input = input("Threads: ").strip()
    threads = None
    if threads_input:
        try:
            threads = int(threads_input)
            if threads <= 0:
                print("  Warning: Invalid thread count, using default")
                threads = None
        except ValueError:
            print("  Warning: Invalid thread count, using default")
            threads = None

    print("\nEnter computation name (optional):")
    print("  (used for output files if saving)")
    name = input("Name: ").strip()
    if not name:
        name = None

    print("\nPrint result in symbolic form? (y/n)")
    symbolic_input = input("Symbolic: ").strip().lower()
    symbolic = symbolic_input in ["y", "yes", "true", "1"]

    format_type = "pretty"
    if symbolic:
        print(f"\nChoose symbolic format ({', '.join(VALID_FORMATS)}):")
        format_input = input("Format [pretty]: ").strip().lower()
        if format_input in VALID_FORMATS:
            format_type = format_input

    print("\nSave the output?")
    save_input = input("Save: ").strip().lower()
    save = save_input in ["y", "yes", "true", "1"]

    print("\n" + "=" * 60)
    print("Running computation...")
    print("=" * 60 + "\n")

    return {
        "braid": braid_input,
        "degree": degree,
        "threads": threads,
        "name": name,
        "symbolic": symbolic,
        "format_type": format_type,
        "save_data": save
    }


def _print_result(result: dict, symbolic: bool = False, format_type: str = "pretty") -> None:
    """Helper function to print result in requested format."""
    if symbolic:
        if SYMPY_AVAILABLE:
            print_symbolic_result(result, format_type=format_type, show_matrix=False)
        else:
            print("Error: SymPy is required for symbolic output. Install with: pip install sympy")
            print("Falling back to JSON output:")
            print(json.dumps(result, indent=2, sort_keys=True))
    else:
        print(json.dumps(result, indent=2, sort_keys=True))


def handle_interactive() -> None:
    """Handle enhanced interactive mode when called directly."""
    try:
        from ..interactive import run_enhanced_interactive
        run_enhanced_interactive()
    except ImportError as e:
        typer.echo(f"Enhanced interactive mode not available ({e}). Using basic mode.")
        handle_basic_interactive()


def handle_basic_interactive() -> None:
    """Handle basic interactive mode (fallback)."""
    params = _prompt_interactive()

    braid = parse_int_list(params["braid"])
    if not braid:
        raise ValueError("Could not parse braid into a non-empty list of integers")

    kwargs = {
        "symbolic": params["symbolic"],
        "save_data": params["save_data"]
    }
    if params["threads"] is not None:
        kwargs["threads"] = params["threads"]
    if params["name"] is not None:
        kwargs["name"] = params["name"]

    result = fk(braid, params["degree"], **kwargs)
    _print_result(result, params["symbolic"], format_type=params.get("format_type", "pretty"))
