"""Generate a Stata do-file for the selected research design."""
from __future__ import annotations

import os

from .design import get_design
from .spec import Spec


def generate_dofile(spec: Spec) -> str:
    return get_design(spec.estimator).estimation_stata(spec)


def write_dofile(spec: Spec, path: str | None = None) -> str:
    if path is None:
        path = os.path.join(spec.workdir, "econd2p_gen.do")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(generate_dofile(spec))
    return path
