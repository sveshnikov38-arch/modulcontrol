#!/usr/bin/env bash
# W17-FINAL-ACCEPTANCE §3 — userspace setup of a REAL clamd (no root required).
# Reproducible procedure: Debian packages → dpkg -x extraction → freshclam → clamd.
set -euo pipefail

PREFIX="${CLAMAV_PREFIX:-/tmp/my-project/w17-final-clamav}"
PORT="${CLAMAV_PORT:-3310}"
DATA_DIR="$PREFIX/var/lib/clamav"
RUN_DIR="$PREFIX/run"
LIB_DIR="$PREFIX/root/usr/lib/x86_64-linux-gnu"

mkdir -p "$PREFIX/debs" "$PREFIX/root" "$DATA_DIR" "$RUN_DIR"
cd "$PREFIX/debs"

# 1) тянем официальные пакеты (Debian trixie) и распаковываем в userspace prefix
for pkg in clamav-daemon clamav-freshclam clamav-base libclamav12 libmspack0t64; do
  if [ ! -f "${pkg}"_*.deb ] && ! ls "${pkg}"_*.deb >/dev/null 2>&1; then
    apt-get download "$pkg"
  fi
  dpkg -x "${pkg}"_*.deb "$PREFIX/root/"
done

# 2) конфиги (userspace-пути, текущий UID, без root)
cat > "$RUN_DIR/clamd.conf" <<EOF
LogFile $RUN_DIR/clamd.log
LogFileMaxSize 0
LogTime yes
DatabaseDirectory $DATA_DIR
TCPSocket $PORT
TCPAddr 127.0.0.1
MaxThreads 4
MaxScanSize 100M
MaxFileSize 100M
StreamMaxLength 100M
MaxFiles 5000
MaxRecursion 8
ReadTimeout 30
ExitOnOOM yes
EOF
cat > "$RUN_DIR/freshclam.conf" <<EOF
DatabaseDirectory $DATA_DIR
UpdateLogFile $RUN_DIR/freshclam.log
LogTime yes
DatabaseMirror database.clamav.net
EOF

# 3) сигнатурные БД (main.cvd ~89MB + daily.cvd + bytecode.cvd)
export LD_LIBRARY_PATH="$LIB_DIR"
"$PREFIX/root/usr/bin/freshclam" --config-file="$RUN_DIR/freshclam.conf" \
  --datadir="$DATA_DIR"

# 4) запуск демона (по умолчанию не daemonize — для battery/супервизора)
exec "$PREFIX/root/usr/sbin/clamd" --config-file="$RUN_DIR/clamd.conf"
