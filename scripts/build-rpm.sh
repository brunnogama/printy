#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
NAME="printy"
VERSION="1.1.0"
BUILD_ROOT="$(mktemp -d)"
trap 'rm -rf "${BUILD_ROOT}"' EXIT

mkdir -p "${BUILD_ROOT}"/{BUILD,RPMS,SOURCES,SPECS,SRPMS}
mkdir -p "${ROOT_DIR}/dist"

TARBALL="${BUILD_ROOT}/SOURCES/${NAME}-${VERSION}.tar.gz"
tar \
    --exclude='.git' \
    --exclude='dist' \
    --exclude='__pycache__' \
    --exclude='*.pyc' \
    --transform "s,^\.,${NAME}-${VERSION}," \
    -czf "${TARBALL}" \
    -C "${ROOT_DIR}" .

cp "${ROOT_DIR}/packaging/${NAME}.spec" "${BUILD_ROOT}/SPECS/${NAME}.spec"

rpmbuild \
    --define "_topdir ${BUILD_ROOT}" \
    -ba "${BUILD_ROOT}/SPECS/${NAME}.spec"

cp "${BUILD_ROOT}"/RPMS/noarch/*.rpm "${ROOT_DIR}/dist/"
cp "${BUILD_ROOT}"/SRPMS/*.rpm "${ROOT_DIR}/dist/"

echo ""
echo "RPM gerado com sucesso em ${ROOT_DIR}/dist/:"
ls -lh "${ROOT_DIR}/dist/"
