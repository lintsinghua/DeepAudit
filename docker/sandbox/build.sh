#!/bin/bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

usage() {
    echo "Usage: ${0##*/} [base [--tag-legacy] | legacy]"
    echo "  base          Build deepaudit/sandbox-base:latest (default)."
    echo "  --tag-legacy  Also tag the base image as deepaudit/sandbox:latest."
    echo "  legacy        Build the original Dockerfile as deepaudit/sandbox:latest."
}

if [[ ${1:-} == --help || ${1:-} == -h ]]; then
    usage
    exit 0
fi

image=deepaudit/sandbox-base:latest
dockerfile=Dockerfile.base
if [[ ${1:-} == legacy ]]; then
    image=deepaudit/sandbox:latest
    dockerfile=Dockerfile
    shift
elif [[ ${1:-} == base ]]; then
    shift
fi

tags=(-t "$image")
if [[ $dockerfile == Dockerfile.base && ${1:-} == --tag-legacy ]]; then
    tags+=(-t deepaudit/sandbox:latest)
    shift
fi
if (( $# )); then
    usage >&2
    exit 2
fi

DOCKER_BUILDKIT=1 docker build -f "$SCRIPT_DIR/$dockerfile" "${tags[@]}" "$SCRIPT_DIR"
docker run --rm --network none "$image" sh -ec 'python3 --version; node --version'
