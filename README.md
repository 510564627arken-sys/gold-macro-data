# 宏观数据自动更新仓库（GitHub Actions · 平铺版）

**作用**：每天 13:30/23:30 UTC 自动拉取 FRED/CFTC/Yahoo 数据 → 按回测公式重算 5 个宏观 CSV → 发布 `live/` 精简版（自动生成，无需上传）。
**EA 端**（VPS 上的 GoldEngine）每 2 小时查一次 stamp，变化才自动下载追加 —— 全程零人工，本机可关机。

## 一次性搭建（约 10 分钟，全网页操作）

1. 新建仓库（如 `gold-macro-data`），可见性 **Public（公开）**：
   仓库里只有公开市场数据；`raw.githubusercontent.com` 对私有仓库要求 token，EA 端无法使用。
   FRED API key 存在 **Actions Secrets**（加密，绝不进仓库）。
2. **Add file → Upload files** → 把本文件夹里 **7 个平铺文件**一次性拖入（全部在根目录，无子文件夹）：
   - `update_macro.py`
   - `README.md`
   - `tips10y_fred.csv`
   - `cot_gold_pct.csv`
   - `cot_gold_net.csv`（历史种子，勿删）
   - `gld_pct.csv`
   - `gsr_pct.csv`
   - `spx_daily.csv`
3. **Create new file**：文件名填 `.github/workflows/update.yml`（GitHub 自动建目录），
   粘贴 workflow 内容（见下）→ Commit。
4. 注册 FRED 免费 API key：https://fred.stlouisfed.org/docs/api/api_key.html
   → 仓库 Settings → Secrets and variables → Actions → New repository secret：
   名 `FRED_API_KEY`，值 = 你的 key。
5. Actions 标签页确认 workflow 未禁用（首次需 Enable）→ 手动 **Run workflow** 跑一次变绿。

## workflow 内容（`.github/workflows/update.yml`）

```yaml
name: macro-data-update
on:
  schedule:
    - cron: '30 13 * * *'   # 美股盘前（FRED TIPS 发布后）
    - cron: '30 23 * * *'   # 美股收盘后（GLD/GSR/SPX、周五 COT）
  workflow_dispatch: {}

jobs:
  update:
    runs-on: ubuntu-latest
    permissions:
      contents: write
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: '3.12'
      - name: Run updater
        env:
          FRED_API_KEY: ${{ secrets.FRED_API_KEY }}
        run: python update_macro.py
      - name: Commit updates
        run: |
          git config user.name "macro-bot"
          git config user.email "macro-bot@users.noreply.github.com"
          git add *.csv live
          git diff --cached --quiet || git commit -m "data $(date -u +%Y-%m-%d)"
          git push
```

## 校验

- Actions 手动 Run 一次 → 绿色；
- 打开 `https://raw.githubusercontent.com/<用户名>/gold-macro-data/main/live/stamp.txt` 应显示当天时间。

## 数据公式（与回测逐字一致，勿改）

| 文件 | 公式 / 源 |
|---|---|
| tips10y_fred.csv | FRED DFII10 原始日值（缺失写空） |
| cot_gold_pct.csv | CFTC 期货版年度包 `fut_disagg_txt_<年>.zip`；net = MM多−MM空；pct = net 滚动 260 周分位（min 52） |
| gld_pct.csv | Yahoo GLD **日成交量** 滚动 60 日分位（min 30） |
| gsr_pct.csv | Yahoo GC=F/SI=F 收盘比 滚动 60 日分位（min 30） |
| spx_daily.csv | Yahoo ^GSPC 收盘原始值 |
