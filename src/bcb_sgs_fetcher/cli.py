#!/usr/bin/env python3

"""Standalone CLI para bcb-sgs-fetcher (fina; comandos vivem em plugin.py)."""

from __future__ import annotations

from quantilica.core.standalone import load_host_app, standalone_main

app, _PLUGIN_ERROR = load_host_app(f"{__package__}.plugin")


def main(argv: list[str] | None = None) -> None:
    """Executar a CLI do bcb-sgs-fetcher.

    Args:
        argv (list[str]): Argumentos a parsear; None usa sys.argv.

    Raises:
        SystemExit: Sempre — 0 em sucesso (via Typer), 1 se o host
            (typer/rich/quantilica-cli) não estiver instalado.
    """
    standalone_main(app, _PLUGIN_ERROR, install_name="bcb-sgs", argv=argv)


if __name__ == "__main__":
    main()
