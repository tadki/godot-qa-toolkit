# 来源与许可声明 — c3r6 录制件内嵌的 GUT 字体与图标导入数据

SEE-1702 §SPEC-036（D-004 之二）。本声明只做记录，不改录制件、不重录；
相对基点本目录只新增本文件。

## 内嵌的是什么

`template.json` 的 `template_snapshot` 里的 `.godot/imported/` 是录制现场
Godot 4.6.2 导入器生成的导入产物，其中**内嵌的 GUT 附带字体与图标数据**
为以下两 类，共 **28 个文件，解码后合计 996,587 字节**：

- `*.fontdata` 13 个（875,323 字节）：12 个 TTF 字体的位图化字库
  （Anonymous Pro / Courier Prime / Lobster Two 各 4 款字重）+
  1 个 BMFont 位图字库（source_code_pro.fnt）；
- `*.ctex` 15 个（121,264 字节）：GUT 图标与字体无关的 UI 纹理压缩产物
  （GutIconV2 两款、GUT 插件 icon.png、gui/images 下的 6 个小图标、
  4 个 GUT 自带的 Folder/Script/HSplitContainer/VSplitContainer 矢量图标）。

实测口径（2026-12-05）：解码 `template_snapshot` 中全部 `___B64___` 前缀
条目并按上述两类归类计数，875,323 + 121,264 = 996,587 字节。快照里其余
条目（`.md5` 侧车、`.godot/editor/*` 折叠状态、`uid_cache.bin`、工程源
文件等）不是 GUT 资产本体，不在本声明范围。

## 来源

全部出自 KOL 检出（KingOfLikes-Godot）随附的 **GUT 9.6.0**
（`addons/gut/plugin.cfg`：`version="9.6.0"`，author Butch Wesley）。

## 许可与版权人

| 对象 | 许可 | 版权人 | 取证位置 |
| --- | --- | --- | --- |
| GUT 本体（含 GutIconV2、gui/images 图标、source_code_pro.fnt 的随附载体） | MIT | Tom "Butch" Wesley（版权行 `Copyright (c) 2018 Tom "Butch" Wesley`） | KOL `addons/gut/LICENSE.md` |
| Anonymous Pro（4 款） | SIL Open Font License 1.1 | (c) 2009, Mark Simonson（Reserved Font Name "Anonymous Pro"） | KOL `addons/gut/fonts/OFL.txt` 首段；TTF name 表同 |
| Courier Prime（4 款） | SIL Open Font License 1.1 | Copyright 2015 The Courier Prime Project Authors（Quote-Unquote Apps / Alan Dague-Greene） | KOL `addons/gut/fonts/CourierPrime-Regular.ttf` name 表 |
| Lobster Two（4 款） | SIL Open Font License 1.1 | (c) 2011, Pablo Impallari（www.impallari.com，Reserved Font Name "Lobster"） | KOL `addons/gut/fonts/LobsterTwo-Regular.ttf` name 表 |
| Source Code Pro（位图化 fnt） | SIL Open Font License 1.1 | © 2023 Adobe（Reserved Font Name "Source"） | 上游 `adobe-fonts/source-code-pro` release 分支 `LICENSE.md`；KOL 检出内 `addons/gut/source_code_pro.fnt` 文件本体无版权串，特此注明取证来源 |

GUT 的 MIT 全文见 KOL `addons/gut/LICENSE.md`；Anonymous Pro 的 OFL 1.1
全文见 KOL `addons/gut/fonts/OFL.txt`；其余三款的 OFL 1.1 为同一许可证
文本（SIL Open Font License Version 1.1）。

## 内嵌产物 → KOL 检出内实际文件对照

`*.fontdata`（13 个，源资产均为 TTF/fnt 原文件）：

| 内嵌导入产物 | KOL 检出内源文件 |
| --- | --- |
| `AnonymousPro-{Bold,BoldItalic,Italic,Regular}.ttf-*.fontdata` | `addons/gut/fonts/AnonymousPro-{Bold,BoldItalic,Italic,Regular}.ttf` |
| `CourierPrime-{Bold,BoldItalic,Italic,Regular}.ttf-*.fontdata` | `addons/gut/fonts/CourierPrime-{Bold,BoldItalic,Italic,Regular}.ttf` |
| `LobsterTwo-{Bold,BoldItalic,Italic,Regular}.ttf-*.fontdata` | `addons/gut/fonts/LobsterTwo-{Bold,BoldItalic,Italic,Regular}.ttf` |
| `source_code_pro.fnt-*.fontdata` | `addons/gut/source_code_pro.fnt` |

`*.ctex`（15 个，源资产均为图标）：

| 内嵌导入产物 | KOL 检出内源文件 |
| --- | --- |
| `GutIconV2_base.png-*.ctex` | `addons/gut/images/GutIconV2_base.png` |
| `GutIconV2_no_shine.png-*.ctex` | `addons/gut/images/GutIconV2_no_shine.png` |
| `icon.png-*.ctex` | `addons/gut/icon.png` |
| `arrow.png-*.ctex` | `addons/gut/gui/arrow.png` |
| `play.png-*.ctex` | `addons/gut/gui/play.png` |
| `eyey.png-*.ctex` | `addons/gut/images/eyey.png` |
| `green.png-*.ctex` | `addons/gut/images/green.png` |
| `red.png-*.ctex` | `addons/gut/images/red.png` |
| `yellow.png-*.ctex` | `addons/gut/images/yellow.png` |
| `Folder.svg-*.ctex` | `addons/gut/images/Folder.svg` |
| `Script.svg-*.ctex` | `addons/gut/images/Script.svg` |
| `HSplitContainer.svg-*.ctex`（含 `.editor.ctex` 与 `.editor.meta` 两个派生条目） | `addons/gut/images/HSplitContainer.svg` |
| `VSplitContainer.svg-*.ctex`（含 `.editor.ctex` 与 `.editor.meta` 两个派生条目） | `addons/gut/images/VSplitContainer.svg` |

说明：`.editor.*` 派生条目计入上面 15 个 `.ctex` 的口径内（imported 目录
下 15 个 `.ctex` 后缀条目逐一对账）。
