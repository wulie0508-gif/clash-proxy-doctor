#!/bin/bash
# Run only on a disposable GitHub-hosted Mac. The tests change its active network service.
set -euo pipefail
[[ $(uname -s) == Darwin && ${RUNNER_ENVIRONMENT:-} == github-hosted ]] || {
  echo "Native acceptance requires a disposable GitHub-hosted Mac." >&2
  exit 2
}
ROOT=$(cd "$(dirname "$0")/.." && pwd)
SCRATCH=$(mktemp -d "$RUNNER_TEMP/clash-doctor.XXXXXX")
export DOCTOR_NATIVE_TEMP="$SCRATCH"
VOLUME="$SCRATCH/volume"
mkdir -p "$VOLUME"
case $(uname -m) in
  arm64)
    CORE_ASSET=mihomo-darwin-arm64-v1.19.34.gz
    CORE_SHA=1a7a20eca63fbbaec90137717465bfde488d0db2a3a79b8fadebf9b2545b6e4c
    APP_ASSET=Clash.Verge_2.5.10_aarch64.dmg
    APP_SHA=40d4a7da4543d75f573a5cfcc31543b0b4bf7e02caa122a9ca50654859585839
    ;;
  x86_64)
    CORE_ASSET=mihomo-darwin-amd64-compatible-v1.19.34.gz
    CORE_SHA=703bceaa494732fa456f47e6ac2f06bf0bc5593d4c927d5f61e10f1a31039c37
    APP_ASSET=Clash.Verge_2.5.10_x64.dmg
    APP_SHA=b1d6938680f3e411b5961e56591faaa92c95e9676f54ebfdfa98b7eab374023e
    ;;
  *) echo "Unsupported CPU architecture." >&2; exit 2 ;;
esac
fetch() {
  curl --fail --silent --show-error --location --retry 2 --connect-timeout 10 --max-time 120 "$1" -o "$2"
  echo "$3  $2" | shasum -a 256 -c -
}
fetch "https://github.com/MetaCubeX/mihomo/releases/download/v1.19.34/$CORE_ASSET" "$SCRATCH/core.gz" "$CORE_SHA"
gzip -dc "$SCRATCH/core.gz" > "$SCRATCH/mihomo"
chmod 755 "$SCRATCH/mihomo"
"$SCRATCH/mihomo" -v
if [[ ${DOCTOR_DEFAULTS_ONLY:-0} == 1 ]]; then
  exec python -B -u "$ROOT/tests/macos_acceptance.py"
fi
if [[ ${DOCTOR_SCENES_ONLY:-0} == 1 ]]; then
  export MIHOMO_BIN="$SCRATCH/mihomo"
  export HOME="$SCRATCH/install-home"
  mkdir -p "$HOME"
  "$ROOT/install.sh" --bin
  "$HOME/.local/bin/clash-region" --help
  "$HOME/.local/bin/clash-feel" --help
  exec python -B -m pytest -v "$ROOT/tests/test_scene_diagnostics.py" "$ROOT/tests/test_region_parse.py"
fi
fetch "https://github.com/clash-verge-rev/clash-verge-rev/releases/download/v2.5.10/$APP_ASSET" "$SCRATCH/verge.dmg" "$APP_SHA"
hdiutil attach -readonly -nobrowse -mountpoint "$VOLUME" "$SCRATCH/verge.dmg" >/dev/null
trap 'hdiutil detach "$VOLUME" -quiet || true' EXIT
APP=$(find "$VOLUME" -maxdepth 1 -name '*.app' -print -quit)
ditto "$APP" "$SCRATCH/Clash Verge.app"
export DOCTOR_HELPER_INSTALLER=$(find "$SCRATCH/Clash Verge.app/Contents" -type f -name 'clash-verge-service-install' -print -quit)
test -x "$DOCTOR_HELPER_INSTALLER"
(
  export HOME="$SCRATCH/install-home"
  mkdir -p "$HOME"
  "$ROOT/install.sh"
  python3 "$HOME/.workbuddy/skills/clash-proxy-doctor/scripts/doctor.py" --help
  "$ROOT/install.sh" --bin
  "$HOME/.local/bin/clash-doctor" --help
  "$HOME/.local/bin/clash-bench" --help
  "$HOME/.local/bin/clash-fix" --help
  echo 'PASS 17 README fresh install, idempotent install and three commands'
)
python -B -u "$ROOT/tests/macos_acceptance.py"
