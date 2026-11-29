#!/bin/bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

usage() {
    cat <<EOF
Usage: ${0##*/} [base|jvm-go|native|deep|all|legacy] [options]

  base          Build deepaudit/sandbox-base:latest (default).
  jvm-go        Build the Java and Go tools.
  native        Build the C/C++ and Rust tools.
  deep          Build Joern for Layer B analysis.
  all           Build base and all three extensions.
  legacy        Build the original Dockerfile as deepaudit/sandbox:latest.

  --tag-legacy  Also tag base as deepaudit/sandbox:latest (base or all).
  --with-codeql Include the separately licensed CodeQL bundle (deep or all).
  --platform    Target linux/amd64, linux/arm64, or a comma-separated list.
  -h, --help    Show this help.

An extension builds its base if missing locally. Images are loaded into Docker
and checked offline on each requested platform. Loading multiple platforms
requires a multi-platform image store.
EOF
}

fail() {
    echo "$*" >&2
    usage >&2
    exit 2
}

profile=
platforms=${DOCKER_DEFAULT_PLATFORM:-}
tag_legacy=false
with_codeql=false
while (( $# )); do
    case "$1" in
        base|jvm-go|native|deep|all|legacy)
            [[ -z $profile ]] || fail "Choose one profile."
            profile=$1 ;;
        --tag-legacy) tag_legacy=true ;;
        --with-codeql) with_codeql=true ;;
        --platform)
            [[ $# -gt 1 && -n $2 && $2 != -* ]] || fail "--platform requires a target."
            platforms=$2
            shift ;;
        --platform=?*) platforms=${1#*=} ;;
        -h|--help) usage; exit 0 ;;
        *) fail "Unknown argument: $1" ;;
    esac
    shift
done
profile=${profile:-base}
if [[ $tag_legacy == true && $profile != base && $profile != all ]]; then
    fail "--tag-legacy applies to base or all."
fi
if [[ $with_codeql == true && $profile != deep && $profile != all ]]; then
    fail "--with-codeql applies to deep or all."
fi
platforms=${platforms:-$(docker version --format '{{.Server.Os}}/{{.Server.Arch}}')}
IFS=, read -r -a targets <<< "$platforms"

build_profile() {
    local name=$1 image="deepaudit/sandbox-$1:latest" dockerfile="Dockerfile.$1" target
    local check='python3 --version; node --version'
    local args=(--load --platform "$platforms")
    case "$name" in
        base)
            if [[ $tag_legacy == true ]]; then
                args+=(-t deepaudit/sandbox:latest)
            fi
            ;;
        legacy)
            image=deepaudit/sandbox:latest
            dockerfile=Dockerfile ;;
        jvm-go)
            check='java -version; go version; gopls version; gosec -version; jdtls --help >/dev/null' ;;
        native)
            check='clangd --version; cppcheck --version; flawfinder --version; rust-analyzer --version' ;;
        deep)
            check='getent hosts "$(hostname)" >/dev/null; java -version; joern --help; joern-parse --help'
            if [[ $with_codeql == true ]]; then
                args+=(--build-arg INSTALL_CODEQL=true)
                check+='; codeql version --format=terse'
            fi
            ;;
    esac
    DOCKER_BUILDKIT=1 docker build "${args[@]}" -f "$SCRIPT_DIR/$dockerfile" -t "$image" "$SCRIPT_DIR"
    for target in "${targets[@]}"; do
        docker run --rm --network none --platform "$target" "$image" sh -ec "$check"
    done
}

case "$profile" in
    all)
        for name in base jvm-go native deep; do
            build_profile "$name"
        done
        ;;
    base|legacy) build_profile "$profile" ;;
    *)
        for target in "${targets[@]}"; do
            if ! docker image inspect --platform "$target" deepaudit/sandbox-base:latest >/dev/null 2>&1; then
                build_profile base
                break
            fi
        done
        build_profile "$profile" ;;
esac
