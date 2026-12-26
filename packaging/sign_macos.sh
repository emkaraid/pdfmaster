#!/bin/bash
# Запуск только на одноразовом сборочном агенте GitHub Actions.
set -euo pipefail
app="dist/PDFMaster.app"
if [[ -z "${MAC_SIGN_P12:-}" ]]; then
    codesign --force --deep --sign - "$app"
else
    : "${MAC_SIGN_PASSWORD:?}" "${MAC_SIGN_IDENTITY:?}"
    [[ "$MAC_SIGN_IDENTITY" == "Developer ID Application: "* ]]
    dir=$(mktemp -d)
    chain="$dir/build.keychain-db"
    cleanup_keys() {
        security delete-keychain "$chain" >/dev/null 2>&1 || true
        rm -f "$dir/identity.p12"
    }
    trap cleanup_keys EXIT
    key=$(openssl rand -hex 24)
    printf %s "$MAC_SIGN_P12" | base64 -D > "$dir/identity.p12"
    security create-keychain -p "$key" "$chain"
    security unlock-keychain -p "$key" "$chain"
    security import "$dir/identity.p12" -k "$chain" -P "$MAC_SIGN_PASSWORD" -T /usr/bin/codesign
    security set-key-partition-list -S apple-tool:,apple:,codesign: -s -k "$key" "$chain" >/dev/null
    codesign --force --deep --options runtime --timestamp --keychain "$chain" --sign "$MAC_SIGN_IDENTITY" "$app"
fi
codesign --verify --deep --strict "$app"
