CLI Reference
=============

.. code-block:: bash

    scitex-cards --help
    scitex-cards --help-recursive    # flattened help for every subcommand

.. list-table::
   :header-rows: 1
   :widths: 42 58

   * - Command
     - Purpose
   * - ``render-graph [-o PNG] [--print-mermaid]``
     - Render the dependency graph to PNG (or print mermaid source).
   * - ``list-tasks [--json]``
     - List resolved tasks (id / status / title).
   * - ``export --format markdown [--detail LEVEL] [--group-by FIELD] [-o NEW_FILE --yes] [--dry-run]``
     - Export a deterministic Markdown task list (stdout by default).
   * - ``board start [--port N] [--no-browser]``
     - Launch the web board for the configured store.
   * - ``list-python-apis [-v/-vv/-vvv] [--json]``
     - Introspect the public Python API.
   * - ``mcp list-tools [--json]``
     - List the available MCP tools.
   * - ``skills {list, get, install}``
     - List / print / install the bundled agent skills.
   * - ``install-shell-completion [--shell bash|zsh|fish]``
     - Install tab-completion (cache-file pattern).
   * - ``print-shell-completion [--shell ...]``
     - Print the completion script for eval / sourcing.

Universal flags
---------------

- ``-h``, ``--help`` — usage with an example (every command).
- ``--help-recursive`` — flatten help for all subcommands (top level).
- ``--json`` — machine-readable output on every data-reading command.
- ``-V``, ``--version`` — print ``scitex-cards/X.Y.Z``.

Set ``SCITEX_STORE_DSN`` to select your PostgreSQL store. See
:doc:`quickstart` for store configuration.
