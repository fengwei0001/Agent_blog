# Agent Blog｜Anthropic 研究译读

本站是独立、非官方的中文读本。`catalog.json` 记录读者指定的 Anthropic 官方文章，按提交顺序排列；跟踪的是这批清单，不声称覆盖 Anthropic 历史上所有发布。

## 翻译与原图规范（所有文章适用）

1. **先读完整官网正文。** 核对英文题名、原始发布日期、作者和文章范围；补齐网页抓取截断的部分。原文正文、同页附录、脚注、致谢、图表与跨页链接按原顺序保留。链接出去的论文或数据另列，不默认算入该博客正文。没有完整译文时必须标为待译、节译或原创导读，不能把自动摘要或初稿冒充全文。
2. **优先使用原博客中的官方原图。** 正文图表和有信息价值的配图按原顺序放置；优先取原文所引用的最高分辨率官方文件，核实 MIME、可访问性和原比例，不用 AI 重绘、截屏或替换图表。保留高清原图链接；为每张图填中文替代文本。确实无法嵌入时，提供原图链接并明确原因，不编造替代图。纯装饰封面可以不嵌入，勿当成正文图表。
3. **每张嵌入原图下另写详细中文「编者图解」。** 有原图注时先忠实翻译原图注，再用独立区块讲清如何看图、图例/坐标/颜色/样本、关键比较和结论适用范围；流程图说明输入、输出及分支。没有原图注时注明。把推断与原文分开，不把相关性说成因果，不从低分辨率图里猜数字。示例提示词或可见标注需要时在图解中给中文释义。
4. **忠实而地道。** 不删数据、条件、分母、置信区间、模型版本及作者保留意见；区分论文自己的结论与编者观察。人名、API、命令、标识符及必要英文术语保留。发布前逐段对照，并核对内部锚点、链接、表格与移动端原图可读性。
5. **安全内容以防御视角处理。** 描述研究问题、总体发现、适用范围和缓解措施，不复刻可用于攻击、漏洞利用或有害双重用途流程的操作细节；如因此不能完整译出，应标明为导读或节译，不宣称无删节。
6. **原文公开可读不等于获准公开转载。** 公开全文及原图前分别核实开放许可或书面授权，记录适用范围、来源和署名要求。原图外链也不能替代对使用权限的判断。未确认时，全文留在本地校对区，公开版只放独立原创导读或原文书目。Claude 宪章页的 CC0 声明只覆盖正式宪章正文，不自动覆盖前言、致谢、周边博客或配图。

## 内容结构

- `catalog.json`：每条含 `slug`、`title`、`topic` 和官方 `source`。占位题名可先按原文主题写，进入成稿后以核对的正式题名为准。同一 `slug` 仅登记一次。若官网论文页正文只有摘要，填写 `sourceKind: "abstract"`；索引把摘要全译、摘要节译分别显示，不计为博文正文或论文全文。
- `notes/<slug>.json`：公开原创导读。`title`、`originalTitle`、`description`、`sections` 及核实过的原文日期 `date`（`YYYY-MM-DD`）必填。每节含 `id`、`title` 和 `paragraphs` 字符串数组。导读不是逐句翻译；在适用时用文字解读原文图表。
- `drafts/<slug>.json`：仅本机校对全文或节译；元信息同上，每节用 `html` 代替 `paragraphs`。 HTML 只使用静态语义标签。`effective-context-engineering-for-ai-agents.html` 是既有独立译文的保留样式，仅用于本地预览。整个 `drafts/` 被 Git 忽略，不应强制添加。
- `translations/<slug>.json`：只放核对、确认许可且可公开的译文，格式同草稿。需在同一条目录记录中填写 `rights`：`label`（许可/授权名称）、`source`（可核验的 HTTPS 依据）、`scope`（文字与图片的覆盖范围），以及布尔 `images`。若图片授权未确认，不在公开版嵌入原图，改用链接并解释。公开译文必须明确填 `edition: "full"`（经逐段核对的全文）或 `edition: "excerpt"`（说明节译范围）。

图示结构示例：

```html
<figure>
  <img src="https://assets.claude.com/official-image.png" alt="描述该图传达的主要信息" loading="lazy">
  <figcaption>原图注的中文翻译（原文没有图注时注明）。</figcaption>
  <p class="figure-note"><strong>编者图解：</strong>说明坐标、颜色与比较口径。</p>
</figure>
```

## 构建、预览与发布

在本目录使用 Python 3.11 或更高版本，不需要安装依赖：

- `python3 build.py` 生成公开版 `build/public/index.html`。仅引用已登记的导读和明确授权的译文；未发布条目只链接原文。不读取本地草稿。
- `python3 build.py --preview` 生成 `build/preview/index.html`，显示本地校对稿和导读。直接双击首页即可阅读；不要把预览目录作为发布源，也不要用公开服务器提供这个目录。
- `python3 build.py --check` / `python3 build.py --preview --check` 校验数据和站点，不写文件。
- GitHub 远程是 `https://github.com/fengwei0001/Agent_blog.git`。确认仓库可见性、权限与发布内容后，在仓库 **Settings → Pages → Source** 选择 **GitHub Actions**。以后推送 `main` 会自动触发 `Deploy Pages`；仅首次开通或需要重跑时从 `main` 手动运行。工作流只上传 `build/public/`，使用相对路径支持 `/Agent_blog/` 项目站地址。
- 不把译稿、未授权媒体、个人资料或凭据误传到 GitHub。公开前核对站点的状态标记、原图回链与署名，并查证工作流和远端地址；本地构建成功不是 Pages 已上线的证明。

视觉参考：[open-design 的 Claude 设计规范](https://github.com/nexu-io/open-design/blob/main/design-systems/claude/DESIGN.md)。沿用暖纸色、宋体标题、陶土点缀和编辑式留白，不使用 Anthropic 官方商标伪装成官方网站。
