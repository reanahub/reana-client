#!/usr/bin/env bash
#
# This file is part of REANA.
# Copyright (C) 2022, 2024, 2026 CERN.
#
# REANA is free software; you can redistribute it and/or modify it
# under the terms of the MIT License; see LICENSE file for more details.

set -o errexit
set -o nounset

# Output helpers shared by all REANA shell scripts; keep them identical.
# shellcheck disable=SC2329
{
    if [ -t 1 ] && [ -z "${NO_COLOR:-}" ]; then STDOUT_COLOUR=true; else STDOUT_COLOUR=false; fi
    if [ -t 2 ] && [ -z "${NO_COLOR:-}" ]; then STDERR_COLOUR=true; else STDERR_COLOUR=false; fi

    print_arrow() {
        if [ "$STDOUT_COLOUR" = true ]; then
            printf '\033[%s;1m==>\033[0m \033[1m%s\033[0m\n' "$1" "$2"
        else
            printf '==> %s\n' "$2"
        fi
    }

    print_label() {
        if [ "$STDERR_COLOUR" = true ]; then
            printf '\033[%s;1m%s:\033[0m %s\n' "$1" "$2" "$3" >&2
        else
            printf '%s: %s\n' "$2" "$3" >&2
        fi
    }

    print_heading() { print_arrow 34 "$*"; }
    print_command() { print_arrow 32 "$*"; }
    print_success() { printf '%s\n' "$*"; }
    print_warning() { print_label 33 Warning "$*"; }
    print_error() { print_label 31 Error "$*"; }

    format_command() {
        local arg display="" quote="'" escaped="'\\''"
        for arg in "$@"; do
            case $arg in
            "{}") ;;
            "" | *[!A-Za-z0-9_./=:,+@%-]*)
                arg="'${arg//$quote/$escaped}'"
                ;;
            esac
            display="$display $arg"
        done
        printf '%s' "${display# }"
    }

    # Not for shell functions (set -e does not apply inside them) or captured
    # output (announce such commands with print_command instead).
    run_cmd() {
        local display status=0
        display=$(format_command "$@")
        print_command "$display"
        "$@" || status=$?
        if [ "$status" -ne 0 ]; then
            print_error "Command \`$display\` exited with status $status."
        fi
        return "$status"
    }
}

if [ $# -eq 0 ]; then
    print_error "Missing reana-client version."
    {
        echo "Usage: $0 <version>"
        echo
        echo "Example: $0 0.8.0"
        echo
        echo "This script creates an AppImage executable for the desired reana-client version."
        echo "Please supply desired reana-client version as an argument. The version must be "
        echo "released on PyPI."
    } >&2
    exit 1
fi

version=$1

if ! [ -x "$(command -v convert)" ]; then
    print_error "No program 'convert'. Please install 'ImageMagick'."
    exit 1
fi

download_python_appimage() {
    run_cmd wget https://github.com/niess/python-appimage/releases/download/python3.8/python3.8.18-cp38-cp38-manylinux1_x86_64.AppImage
    run_cmd chmod +x python3.8.18-cp38-cp38-manylinux1_x86_64.AppImage
    run_cmd wget https://github.com/AppImage/AppImageKit/releases/download/continuous/appimagetool-x86_64.AppImage
    run_cmd chmod a+x appimagetool-x86_64.AppImage
}

extract_python_appimage() {
    run_cmd ./python3.8.18-cp38-cp38-manylinux1_x86_64.AppImage --appimage-extract
}

install_reana_client_into_python_appimage() {
    run_cmd ./squashfs-root/AppRun -m pip install --no-cache-dir "reana-client==$version"
}

modify_python_appimage_to_run_reana_client_by_default() {
    print_command "cd squashfs-root && ln -sf usr/bin/reana-client AppRun"
    (cd squashfs-root && ln -sf usr/bin/reana-client AppRun)
}

test_modified_python_appimage() {
    run_cmd ./squashfs-root/AppRun --help
}

edit_desktop_file() {
    run_cmd mv squashfs-root/usr/share/applications/python3.8.18.desktop squashfs-root/usr/share/applications/reana-client.desktop
    run_cmd sed -i -e 's|^Name=.*|Name=reana-client|g' squashfs-root/usr/share/applications/*.desktop
    run_cmd sed -i -e 's|^Exec=.*|Exec=reana-client|g' squashfs-root/usr/share/applications/*.desktop
    run_cmd sed -i -e 's|^Icon=.*|Icon=reana-client|g' squashfs-root/usr/share/applications/*.desktop
    run_cmd sed -i -e 's|^Comment=.*|Comment=reana-client|g' squashfs-root/usr/share/applications/*.desktop
    run_cmd sed -i -e 's|^Categories=.*|Categories=Science;|g' squashfs-root/usr/share/applications/*.desktop
    rm squashfs-root/*.desktop
    run_cmd cp squashfs-root/usr/share/applications/*.desktop squashfs-root/
}

add_icon() {
    run_cmd wget https://github.com/reanahub/reana/raw/master/docs/logo-reana.png
    run_cmd mkdir -p squashfs-root/usr/share/icons/hicolor/128x128/apps/
    run_cmd convert -size 128x128 logo-reana.png squashfs-root/usr/share/icons/hicolor/128x128/apps/reana-client.png
    run_cmd cp squashfs-root/usr/share/icons/hicolor/128x128/apps/reana-client.png squashfs-root/
}

convert_back_to_reana_client_appimage() {
    run_cmd env VERSION="$version" ARCH=x86_64 ./appimagetool-x86_64.AppImage squashfs-root/
}

test_created_reana_client_appimage() {
    run_cmd "./reana-client-$version-x86_64.AppImage" --help
}

clean_after_ourselves() {
    rm -rf logo-reana.png squashfs-root
    rm -rf appimagetool-x86_64.AppImage python3.8.18-cp38-cp38-manylinux1_x86_64.AppImage
}

download_python_appimage
extract_python_appimage
install_reana_client_into_python_appimage
modify_python_appimage_to_run_reana_client_by_default
test_modified_python_appimage
edit_desktop_file
add_icon
convert_back_to_reana_client_appimage
test_created_reana_client_appimage
clean_after_ourselves
