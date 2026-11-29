#!/usr/bin/env bash
# CHẠY TOÀN BỘ trên máy bằng một lệnh: AI Company (trang quản trị AI) + website chạy thử, tự nối với nhau.
# Cần Docker (Docker Desktop, hoặc Docker Engine + Compose ≥ 2.20). Trên Windows dùng chay.cmd.
#
#   ./chay.sh            khởi động (lần đầu tự tạo mật khẩu ngẫu nhiên; build mất 5–10 phút)
#   ./chay.sh dung       dừng (giữ nguyên dữ liệu)
#   ./chay.sh nhat-ky    xem nhật ký các dịch vụ (Ctrl+C để thoát)
set -euo pipefail
cd "$(dirname "$0")"
G=$'\e[32m'; Y=$'\e[33m'; R=$'\e[31m'; C=$'\e[36m'; B=$'\e[1m'; N=$'\e[0m'
step() { printf '\n%s▸ %s%s\n' "$B" "$*" "$N"; }
die()  { printf '\n%s✘ %s%s\n' "$R" "$*" "$N" >&2; exit 1; }
rand() { od -An -tx1 -N"$1" /dev/urandom | tr -d ' \n'; }

command -v docker >/dev/null 2>&1 || die "Chưa cài Docker. Cài Docker Desktop (https://www.docker.com/products/docker-desktop/) rồi chạy lại."
docker info >/dev/null 2>&1 || die "Docker chưa chạy. Mở Docker Desktop (hoặc: sudo systemctl start docker), chờ biểu tượng xanh rồi chạy lại."
ver="$(docker compose version --short 2>/dev/null | sed 's/^v//')" || die "Thiếu Docker Compose v2 (lệnh 'docker compose')."
IFS=. read -r ma mi _ <<<"$ver"
[ "${ma:-0}" -gt 2 ] || { [ "${ma:-0}" -eq 2 ] && [ "${mi:-0}" -ge 20 ]; } || die "Docker Compose $ver quá cũ (cần ≥ 2.20). Cập nhật Docker Desktop rồi chạy lại."

case "${1:-chay}" in
  dung)    docker compose stop; printf '%sĐã dừng. Dữ liệu được giữ; chạy lại: ./chay.sh%s\n' "$G" "$N"; exit 0 ;;
  nhat-ky) exec docker compose logs --tail 100 -f ;;
  chay)    ;;
  *)       die "Lệnh không rõ: $1 (dùng: ./chay.sh | ./chay.sh dung | ./chay.sh nhat-ky)" ;;
esac

step "Mật khẩu và khóa"
umask 077
if [ ! -f ai-company/.env ]; then
  printf '# Tạo tự động lúc %s. Giữ bí mật; không đưa lên git.\nAICO_DB_PASSWORD=%s\nAICO_MASTER_KEY=%s\n' \
    "$(date '+%Y-%m-%d %H:%M')" "$(rand 24)" "$(rand 32)" > ai-company/.env
  printf '  • Đã tạo ai-company/.env. %sChép tệp này ra nơi an toàn: mất AICO_MASTER_KEY thì phải nhập lại các secret.%s\n' "$Y" "$N"
else
  echo "  • Giữ ai-company/.env"
fi
if [ ! -f .env ]; then
  printf '# Website chạy thử (tạo tự động lúc %s). Đổi cổng website: thêm XUONG_PORT=8081\nXUONG_DB_PASSWORD=%s\n' \
    "$(date '+%Y-%m-%d %H:%M')" "$(rand 24)" > .env
  echo "  • Đã tạo .env (mật khẩu CSDL website chạy thử)"
else
  echo "  • Giữ .env"
fi
umask 022
PORT="$(sed -n 's/^XUONG_PORT=\([0-9]*\).*/\1/p' .env | tail -1)"; PORT="${PORT:-8080}"

step "Dựng và khởi động (lần đầu mất 5–10 phút để tải và build)"
docker compose up -d --build || die "docker compose báo lỗi. Xem chi tiết: docker compose logs --tail 50"

step "Chờ hệ thống sẵn sàng"
ok() { # ok URL: trả 0 khi URL trả HTTP 2xx
  if command -v curl >/dev/null 2>&1; then curl -fsS -o /dev/null --max-time 3 "$1" 2>/dev/null
  else docker compose exec -T web php -r "exit(@file_get_contents('$1') === false ? 1 : 0);" 2>/dev/null; fi
}
ready=0
for _ in $(seq 60); do
  if ok "http://127.0.0.1:3000/api/v1/health/ready" && ok "http://127.0.0.1:$PORT/api/health"; then ready=1; break; fi
  sleep 3
done
[ "$ready" = 1 ] && echo "  • ${G}Đã sẵn sàng${N}" || echo "  • ${Y}Chưa sẵn sàng sau 3 phút: trang quản trị vẫn mở để xem mục nào chưa chạy (./chay.sh nhat-ky).${N}"
link="$(docker compose logs --no-log-prefix connect-website 2>/dev/null | tail -1)"

printf '\n%s✔ Đã chạy toàn bộ.%s\n' "$G$B" "$N"
echo "  Trang quản trị AI:  http://127.0.0.1:3000"
echo "  Website chạy thử:   http://localhost:$PORT   (quản trị: /admin · admin@xuong.local / Demo@12345, dữ liệu mẫu)"
[ -n "$link" ] && echo "  Nối website:        $link"
echo "  Dừng:               ./chay.sh dung   (dữ liệu được giữ) · Nhật ký: ./chay.sh nhat-ky"
open_url="http://127.0.0.1:3000"
if setup="$(docker compose exec -T backend python -m app.cli setup-token 2>/dev/null)"; then
  printf '\n%s%s%s\n' "$C" "$setup" "$N"
  open_url="http://127.0.0.1:3000/thiet-lap"
fi
for o in xdg-open open wslview; do
  if command -v "$o" >/dev/null 2>&1; then "$o" "$open_url" >/dev/null 2>&1 || true; break; fi
done
