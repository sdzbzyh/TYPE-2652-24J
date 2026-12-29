#!/usr/bin/env bash
# 一条命令复现整个工具链（纯 Python 3.9+，无第三方依赖）。
#
#   ./build.sh              # 自检 + 发布集
#   ./build.sh all          # 自检 + 全部补丁（含实验项）
#   ./build.sh clean        # 清掉 dist/
#
# 产物在 dist/（已 gitignore）。任何一步失败都会立刻停下。
set -euo pipefail
cd "$(dirname "$0")"

mode="${1:-release}"

if [[ "$mode" == "clean" ]]; then
  rm -rf dist
  echo "[+] 已清空 dist/"
  exit 0
fi

need=('IBM-1EET73WW(1.19).rom' '$0182000.FL1' '1euj16us.exe')
for f in "${need[@]}"; do
  [[ -f "$f" ]] || { echo "[!] 缺少输入文件: $f"; exit 1; }
done

python3 - <<'PY'
import sys
if sys.version_info < (3, 9):
    sys.exit("[!] 需要 Python 3.9+（当前 %s）" % sys.version.split()[0])
PY

echo "== 1/4 结构自检"
python3 tests/test_pipeline.py

echo
echo "== 2/4 官方更新包解包（危机盘重建）"
python3 scripts/updater_extract.py 1euj16us.exe output/updater >/dev/null
echo "    output/updater/floppy/ 已重建"

echo
echo "== 3/4 构建"
case "$mode" in
  release) python3 scripts/build.py --release --tag release ;;
  all)     python3 scripts/build.py --all --tag all ;;
  *)       echo "[!] 未知模式: $mode（可用 release / all / clean）"; exit 1 ;;
esac

echo
echo "== 4/4 差异审计（与原厂 FL1 对比）"
python3 scripts/bcpvpd.py '$0182000.FL1' /tmp/oem_fl1.bin >/dev/null
python3 scripts/bcpvpd.py "dist/1EET73WW-$mode.FL1" /tmp/new_fl1.bin >/dev/null
python3 scripts/diff_report.py /tmp/oem_fl1.bin /tmp/new_fl1.bin

echo
echo "完成。产物："
ls -la dist/ | sed 's/^/    /'
echo
echo "下一步：先按 docs/VERIFICATION.md 第 0 步做危机盘，再谈刷写。"
