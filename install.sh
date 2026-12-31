#!/bin/sh
set -eu

# Blood Transfusion — zero-friction POSIX sh installer
# Usage:
#   curl -fsSL https://raw.githubusercontent.com/monabji/blood-transfusion/main/install.sh | sh
#   sh install.sh [--from-source] [--version <tag>] [--dir <install-dir>]

REPO="monabji/blood-transfusion"
REPO_URL="https://github.com/${REPO}"
BLOOD_VERSION="v0.0.24"

INSTALL_DIR="${TRANSFUSION_INSTALL_DIR:-$HOME/.local/bin}"
VERSION="${TRANSFUSION_VERSION:-latest}"
FROM_SOURCE=0

TMP_DIR=""
STAGE_BIN=""
ROLLBACK_BIN=""

cleanup() {
    if [ -n "$STAGE_BIN" ] && [ -e "$STAGE_BIN" ]; then
        rm -f "$STAGE_BIN"
    fi
    if [ -n "$TMP_DIR" ] && [ -d "$TMP_DIR" ]; then
        rm -rf "$TMP_DIR"
    fi
}
trap cleanup EXIT INT TERM

log() {
    printf '[transfusion] %s\n' "$1"
}

warn() {
    printf '[transfusion] warning: %s\n' "$1" >&2
}

die() {
    printf '[transfusion] error: %s\n' "$1" >&2
    exit 1
}

usage() {
    cat <<'EOF'
Blood Transfusion installer

Usage:
  sh install.sh [OPTIONS]

Options:
  --from-source       Skip prebuilt release download and build from source
  --version <tag>     Install a specific release tag (default: latest)
  --dir <path>        Install directory (default: $HOME/.local/bin)
  -h, --help          Show this help message

Environment variables:
  TRANSFUSION_INSTALL_DIR   Override install directory (default: $HOME/.local/bin)
  TRANSFUSION_VERSION       Override release version (default: latest)
EOF
}

while [ $# -gt 0 ]; do
    case "$1" in
        --from-source)
            FROM_SOURCE=1
            shift
            ;;
        --version)
            [ $# -ge 2 ] || die "--version requires a value"
            VERSION="$2"
            shift 2
            ;;
        --version=*)
            VERSION="${1#*=}"
            shift
            ;;
        --dir)
            [ $# -ge 2 ] || die "--dir requires a value"
            INSTALL_DIR="$2"
            shift 2
            ;;
        --dir=*)
            INSTALL_DIR="${1#*=}"
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            die "unknown option: $1 (run with --help for usage)"
            ;;
    esac
done

detect_os() {
    raw_os="$(uname -s)"
    case "$raw_os" in
        Linux)  printf 'linux' ;;
        Darwin) printf 'darwin' ;;
        MINGW*|MSYS*|CYGWIN*)
            die "native Windows binaries are not available yet. Run in PowerShell instead: wsl -e sh -c \"curl -fsSL https://raw.githubusercontent.com/${REPO}/main/install.sh | sh\""
            ;;
        *)      die "unsupported OS: ${raw_os} (supported: linux, darwin)" ;;
    esac
}

detect_arch() {
    raw_arch="$(uname -m)"
    case "$raw_arch" in
        x86_64|amd64)  printf 'x86_64' ;;
        aarch64|arm64) printf 'aarch64' ;;
        *)             die "unsupported architecture: ${raw_arch} (supported: x86_64, aarch64)" ;;
    esac
}

download_file() {
    url="$1"
    dest="$2"
    if command -v curl >/dev/null 2>&1; then
        curl -fsSL --proto '=https' --tlsv1.2 -o "$dest" "$url"
    elif command -v wget >/dev/null 2>&1; then
        wget -qO "$dest" "$url"
    else
        die "neither curl nor wget is installed"
    fi
}

sha256_file() {
    target="$1"
    if command -v sha256sum >/dev/null 2>&1; then
        sha256sum "$target" | awk '{print $1}'
    elif command -v shasum >/dev/null 2>&1; then
        shasum -a 256 "$target" | awk '{print $1}'
    else
        die "SHA-256 verification required, but neither sha256sum nor shasum is installed"
    fi
}

find_blood() {
    if command -v blood >/dev/null 2>&1; then
        command -v blood
        return 0
    fi
    if [ -x "$HOME/.blood/bin/blood" ]; then
        printf '%s\n' "$HOME/.blood/bin/blood"
        return 0
    fi
    return 1
}

try_install_prebuilt() {
    os="$1"
    arch="$2"
    out_bin="$3"

    if [ "$VERSION" = "latest" ]; then
        base_url="${REPO_URL}/releases/latest/download"
    else
        base_url="${REPO_URL}/releases/download/${VERSION}"
    fi

    sums_file="${TMP_DIR}/SHA256SUMS.txt"
    log "checking prebuilt release (${VERSION}, ${os}-${arch})..."

    if ! download_file "${base_url}/SHA256SUMS.txt" "$sums_file" 2>/dev/null; then
        warn "no prebuilt release manifest found for ${VERSION}"
        return 1
    fi

    if [ "$VERSION" = "latest" ]; then
        asset_line="$(awk -v suffix="-${os}-${arch}.tar.gz" '
            NF >= 2 {
                f = $2
                sub(/^\*/, "", f)
                if (index(f, "transfusion-") == 1 && substr(f, length(f) - length(suffix) + 1) == suffix) {
                    print $1 " " f
                    exit
                }
            }
        ' "$sums_file")"
    else
        expected_name="transfusion-${VERSION}-${os}-${arch}.tar.gz"
        asset_line="$(awk -v target="$expected_name" '
            NF >= 2 {
                f = $2
                sub(/^\*/, "", f)
                if (f == target) {
                    print $1 " " f
                    exit
                }
            }
        ' "$sums_file")"
    fi

    if [ -z "$asset_line" ]; then
        warn "no prebuilt binary for ${os}-${arch} in release ${VERSION}"
        return 1
    fi

    expected_sha="$(printf '%s' "$asset_line" | awk '{print $1}')"
    asset_name="$(printf '%s' "$asset_line" | awk '{print $2}')"
    tarball="${TMP_DIR}/${asset_name}"

    log "downloading ${asset_name}..."
    if ! download_file "${base_url}/${asset_name}" "$tarball"; then
        warn "failed to download ${asset_name}"
        return 1
    fi

    actual_sha="$(sha256_file "$tarball")"
    if [ "$actual_sha" != "$expected_sha" ]; then
        die "SHA-256 mismatch for ${asset_name}! expected=${expected_sha} actual=${actual_sha} (refusing to install)"
    fi
    log "verified SHA-256 checksum (${actual_sha})"

    extract_dir="${TMP_DIR}/extract"
    mkdir -p "$extract_dir"
    tar -xzf "$tarball" -C "$extract_dir"

    if [ -f "${extract_dir}/transfusion" ]; then
        cp "${extract_dir}/transfusion" "$out_bin"
    else
        found_bin="$(find "$extract_dir" -type f -name transfusion | head -n 1 || true)"
        [ -n "$found_bin" ] || die "archive ${asset_name} did not contain a 'transfusion' binary"
        cp "$found_bin" "$out_bin"
    fi

    chmod 755 "$out_bin"
    if ! "$out_bin" --version >/dev/null 2>&1; then
        warn "downloaded prebuilt binary failed to execute (${asset_name}); incompatible runtime or glibc"
        rm -f "$out_bin"
        return 1
    fi
    return 0
}

build_from_source() {
    out_bin="$1"

    blood_bin="$(find_blood || true)"
    if [ -z "$blood_bin" ]; then
        printf '\n' >&2
        printf '[transfusion] Blood %s is required to build from source.\n' "$BLOOD_VERSION" >&2
        printf 'Install Blood %s and build Blood Transfusion with:\n' "$BLOOD_VERSION" >&2
        printf '  curl -fsSL https://blood-lang.org/install.sh | sh && export PATH="$HOME/.blood/bin:$PATH"\n' >&2
        printf '  git clone --depth 1 %s.git && cd blood-transfusion && blood pkg fetch && blood build --release --opt=s -o "%s/transfusion"\n' "$REPO_URL" "$INSTALL_DIR" >&2
        exit 1
    fi

    log "building from source with ${blood_bin}..."

    if [ -f "./package.blood" ] && grep -q 'name:[[:space:]]*"transfusion"' "./package.blood" 2>/dev/null; then
        src_dir="."
    else
        command -v git >/dev/null 2>&1 || die "git is required to clone ${REPO_URL} for source build"
        src_dir="${TMP_DIR}/src"
        if [ "$VERSION" = "latest" ]; then
            git clone --depth 1 "${REPO_URL}.git" "$src_dir"
        else
            git clone --depth 1 --branch "$VERSION" "${REPO_URL}.git" "$src_dir"
        fi
    fi

    (
        cd "$src_dir"
        "$blood_bin" pkg fetch
        "$blood_bin" build --release --opt=s -o "$out_bin"
    )
    chmod 755 "$out_bin"
}

main() {
    OS="$(detect_os)"
    ARCH="$(detect_arch)"
    TMP_DIR="$(mktemp -d)"

    mkdir -p "$INSTALL_DIR"

    BUILT_BIN="${TMP_DIR}/transfusion"

    if [ "$FROM_SOURCE" -eq 1 ]; then
        log "--from-source requested; skipping prebuilt release check"
        build_from_source "$BUILT_BIN"
    else
        if ! try_install_prebuilt "$OS" "$ARCH" "$BUILT_BIN"; then
            log "falling back to building from source..."
            build_from_source "$BUILT_BIN"
        fi
    fi

    STAGE_BIN="${INSTALL_DIR}/.transfusion.tmp.$$"
    cp "$BUILT_BIN" "$STAGE_BIN"
    chmod 755 "$STAGE_BIN"

    if ! installed_ver="$("$STAGE_BIN" --version 2>&1)" || [ -z "$installed_ver" ]; then
        die "staged binary failed verification (${STAGE_BIN} --version); existing install untouched"
    fi

    TARGET_BIN="${INSTALL_DIR}/transfusion"
    ROLLBACK_BIN="${INSTALL_DIR}/.transfusion.rollback.$$"
    HAD_OLD=0
    if [ -e "$TARGET_BIN" ]; then
        cp -p "$TARGET_BIN" "$ROLLBACK_BIN" || die "could not save the current binary before updating"
        HAD_OLD=1
    fi
    if ! mv -f "$STAGE_BIN" "$TARGET_BIN"; then
        [ "$HAD_OLD" -eq 0 ] || rm -f "$ROLLBACK_BIN"
        die "could not replace ${TARGET_BIN}; existing install left untouched"
    fi
    if ! installed_ver="$("$TARGET_BIN" --version 2>&1)" || [ -z "$installed_ver" ]; then
        if [ "$HAD_OLD" -eq 1 ]; then
            if ! mv -f "$ROLLBACK_BIN" "$TARGET_BIN"; then
                die "new binary failed verification and rollback failed; restore ${ROLLBACK_BIN} to ${TARGET_BIN}"
            fi
        else
            rm -f "$TARGET_BIN"
        fi
        die "installed binary failed verification; previous install restored"
    fi
    [ "$HAD_OLD" -eq 0 ] || rm -f "$ROLLBACK_BIN"
    ROLLBACK_BIN=""
    STAGE_BIN=""

    log "installed ${installed_ver} to ${INSTALL_DIR}/transfusion"

    case ":${PATH}:" in
        *":${INSTALL_DIR}:"*) ;;
        *)
            printf '\nNote: %s is not in your PATH. Add it with:\n' "$INSTALL_DIR"
            printf '  export PATH="%s:$PATH"\n' "$INSTALL_DIR"
            ;;
    esac

    printf '\nGetting started:\n'
    printf '  transfusion                         # Open the terminal app\n'
    printf '  transfusion audit                   # Offline cost & cache-bust audit\n'
    printf '  transfusion on --mode=balanced      # Enable local sub-ms proxy\n'
    printf '  transfusion receipt --png --copy    # Export & copy shareable receipt card\n'
}

main
