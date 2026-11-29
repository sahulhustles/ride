#!/usr/bin/env bash
#
# Generate the typed Dart client from the FastAPI OpenAPI contract.
#
#   ./scripts/gen_sdk.sh
#
# Emits a Dart package at ../flutter/packages/convoy_api. The output is generated and
# gitignored; Flutter integration is a later step.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BACKEND_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
REPO_ROOT="$(cd "${BACKEND_DIR}/.." && pwd)"
OUTPUT_DIR="${REPO_ROOT}/flutter/packages/convoy_api"

GENERATOR="${OPENAPI_GENERATOR:-openapi-generator-cli}"

if ! command -v "${GENERATOR}" >/dev/null 2>&1; then
    echo "error: ${GENERATOR} not found." >&2
    echo "       npm install -g @openapitools/openapi-generator-cli" >&2
    exit 1
fi

cd "${BACKEND_DIR}"
uv run python scripts/export_openapi.py

rm -rf "${OUTPUT_DIR}"
mkdir -p "$(dirname "${OUTPUT_DIR}")"

"${GENERATOR}" generate \
    --input-spec "${BACKEND_DIR}/openapi.json" \
    --generator-name dart \
    --output "${OUTPUT_DIR}" \
    --additional-properties "pubName=convoy_api,pubVersion=0.1.0"

echo "Generated Dart SDK at ${OUTPUT_DIR}"
