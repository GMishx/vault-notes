#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 Gaurav Mishra and Gemini 4 family.

set -euo pipefail

APP_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"

if [[ -n "${VAULT_NOTES_PYTHON:-}" && -x "${VAULT_NOTES_PYTHON}" ]]; then
    PY="${VAULT_NOTES_PYTHON}"
elif [[ -x "${HOME}/.pyenv/versions/vault-notes/bin/python" ]]; then
    PY="${HOME}/.pyenv/versions/vault-notes/bin/python"
elif [[ -x "${HOME}/.pyenv/versions/notes-app/bin/python" ]]; then
    PY="${HOME}/.pyenv/versions/notes-app/bin/python"
elif [[ -x "${APP_DIR}/.venv/bin/python" ]]; then
    PY="${APP_DIR}/.venv/bin/python"
elif [[ -x "${HOME}/.pyenv/shims/python3" ]]; then
    PY="${HOME}/.pyenv/shims/python3"
else
    PY="$(command -v python3)"
fi

cd "${APP_DIR}"
exec "${PY}" "${APP_DIR}/main.py" "$@"
