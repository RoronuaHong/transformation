"""Materials Hub — 核心库(零依赖,Python 3.12)。

负责:目录初始化、文件分类、SHA-256 去重、命名规范化、SQLite 索引、检索。
所有路径相对 HUB 根,索引库为 index/hub.db。
"""
import os
import re
import sys
import json
import time
import obs                                   # 可观测:结构化日志 + 指标埋点(§8 G 维度)
import pickle
import sqlite3
import shutil
import hashlib
import datetime
import subprocess
import threading

HUB = os.path.dirname(os.path.abspath(__file__))
MATERIALS = os.path.join(HUB, "materials")
INGEST = os.path.join(HUB, "ingest")
TRASH = os.path.join(HUB, "trash")
INDEX_DIR = os.path.join(HUB, "index")
OCR_DIR = os.path.join(INDEX_DIR, "ocr")       # 视频画面 OCR 文本 sidecar(派生,可重建)
VISUAL_DIR = os.path.join(INDEX_DIR, "visual")  # 视频/图片画面描述 sidecar(VLM 生成,派生可重建)
ASR_DIR = os.path.join(INDEX_DIR, "asr")        # 视频/音轨转写 sidecar(来自同 job 字幕,派生可重建)
SHOT_DIR = os.path.join(INDEX_DIR, "shots")    # 视频镜头索引 sidecar(派生数据,可随时重建)
PHASH_DIR = os.path.join(INDEX_DIR, "phash")   # dHash 感知哈希 sidecar(派生数据,可随时重建)
TECH_DIR = os.path.join(INDEX_DIR, "tech")     # 技术元数据 sidecar(时长/分辨率/编码/帧率…,派生可重建)
AUTOTAG_DIR = os.path.join(INDEX_DIR, "autotags")  # 受控词表 zero-shot 自动标签 sidecar(SigLIP2,派生可重建)
INDEX_DB = os.path.join(INDEX_DIR, "hub.db")
STATIC = os.path.join(HUB, "static")
THUMBS = os.path.join(INDEX_DIR, "thumbs")  # 视频封面缓存(派生数据,可随时删)
RUN_DIR = os.path.join(INDEX_DIR, "run")              # 入库链路逐步状态记录(每次自动处理更新,派生可重建)
UNDERSTAND_DIR = os.path.join(INDEX_DIR, "understand")  # 结构化理解记录(汇总 sidecar,派生可重建)

# `lang:` 受控词表 = 字幕产物默认包 fununion20(20 语),与
# subtitle_pipeline/langs.py PACKS["fununion20"]、transform/lib/locales.ts 的
# subtitleLangs 严格同步(校验见 tests/test_multilang.py::test_lang_packs_single_source)。
# 站点 UI 路由 locales 仍是 16 语:多出的 it/nl/ms/pl 只作字幕语种,
# 不制造空壳语言路由。模型不能发明别名(见步骤 3)。
HUB_LANGS = ("zh", "zh-Hant", "en", "ja", "ko", "es", "pt", "fr", "de",
             "ru", "ar", "hi", "id", "vi", "th", "tr", "it", "nl", "ms", "pl")
# 兼容旧引用(cli.py / 统计 / 既有测试);新代码请用 HUB_LANGS。
SITE_LANGS = HUB_LANGS
SITE_LANG_SET = set(HUB_LANGS)
_LANG_ALIASES = {
    "zh-cn": "zh", "zh-hans": "zh",
    "zh-tw": "zh-Hant", "zh-hk": "zh-Hant",
    "pt-br": "pt", "pt-pt": "pt",
    "es-mx": "es", "fr-ca": "fr", "fr-fr": "fr",
}


# 外部引用允许的根目录(防路径穿越/越权读取)。素材中心与 subtitle_pipeline 同处一个工作区,
# 默认只允许登记/读取该工作区内的文件;跨工作区的素材可用 VITUAL_HUB_EXT_ROOTS 追加(分号分隔,绝对路径)。
def _load_ext_roots():
    root = os.path.dirname(HUB)                      # 工作区根(素材中心的上一级目录)
    roots = [os.path.realpath(root)]
    extra = os.environ.get("VITUAL_HUB_EXT_ROOTS", "")
    for r in extra.split(";"):
        r = r.strip()
        if r:
            roots.append(os.path.realpath(r))
    return roots

EXT_ROOTS = _load_ext_roots()


def external_path_allowed(p):
    """外部引用路径白名单:realpath 后必须落在某个允许根内,否则视为越权。

    用途:① `ingest_external` 登记时拒绝工作区外的文件;
    ② `/api/file` 读取前再校验一次,即使索引库被写坏,也读不到工作区外的任何文件。"""
    try:
        p = os.path.realpath(p)
    except OSError:
        return False
    return any(p == r or p.startswith(r + os.sep) for r in EXT_ROOTS)

# kinds that get ffmpeg thumbs / visual auto-process
VIDEO_LIKE_KINDS = ("videos",)
# 画面描述(VLM)覆盖的种类:视频/图片。GIF 作为图片子类,按扩展名走多帧采样(见 _extract_frames)。
VISUAL_KINDS = ("videos", "images")
# 视频容器统一归 videos;「是否含音轨」是 has_audio:0/1 分面,不再是独立 kind。
VIDEO_EXTS = {".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v", ".flv", ".ts"}
# 相机原片(CR2/NEF/ARW…):本质是图片子类,归 images + type:raw 分面(不再是一级 kind)。
RAW_EXTS = {".raw", ".cr2", ".cr3", ".nef", ".arw", ".dng", ".orf", ".rw2", ".pef", ".srw", ".x3f"}
# 字幕(SRT/ASS/VTT…):本质是文档子类,归 docs + type:subs 分面(不再是一级 kind)。
SUB_EXTS = {".srt", ".ass", ".ssa", ".vtt", ".sub", ".sbv"}
# 文档子类型:按扩展名细分(type:* 分面),而非独立 kind。
#   srt/ass/...      → type:subs (字幕)
#   pdf              → type:pdf  (PDF)
#   doc/docx/rtf/epub→ type:doc  (文稿)
#   txt/md           → type:text (笔记)
#   xls/xlsx/csv     → type:sheet(表格)
#   ppt/pptx         → type:slide(演示)
#   json/yaml/yml/html→type:data (数据/代码)
DOC_TYPE_BY_EXT = {
    ".srt": "type:subs", ".ass": "type:subs", ".ssa": "type:subs",
    ".vtt": "type:subs", ".sub": "type:subs", ".sbv": "type:subs",
    ".pdf": "type:pdf",
    ".doc": "type:doc", ".docx": "type:doc", ".rtf": "type:doc", ".epub": "type:doc",
    ".txt": "type:text", ".md": "type:text",
    ".xls": "type:sheet", ".xlsx": "type:sheet", ".csv": "type:sheet",
    ".ppt": "type:slide", ".pptx": "type:slide",
    ".json": "type:data", ".yaml": "type:data", ".yml": "type:data", ".html": "type:data",
}
# ── 规范媒体类型(对齐 DAM/图库最佳实践:图/视频/音/文档/矢量/3D/模板/字体)──
# 类型按「资产本质」划分;格式/角色/衍生(原片/GIF/字幕/静音/切片/来源)一律下沉为分面标签:
#   GIF        → images + type:gif
#   相机原片    → images + type:raw
#   字幕        → docs   + type:subs
#   静音画面    → videos + has_audio:0 (+ role:silent-picture 区分 demux 组件)
#   物理切片    → videos + role:clip / type:clip
KINDS = {
    "images": ({".jpg", ".jpeg", ".png", ".webp", ".bmp", ".svg", ".tif", ".tiff",
                ".ico", ".heic", ".gif"} | RAW_EXTS),
    "videos": set(VIDEO_EXTS),          # 容器统一归 videos;音轨有无→has_audio 分面
    "docs": ({".pdf", ".md", ".txt", ".doc", ".docx", ".ppt", ".pptx", ".xls", ".xlsx",
              ".csv", ".json", ".yaml", ".yml", ".html", ".epub", ".rtf"} | SUB_EXTS),
    "audio": {".mp3", ".wav", ".ogg", ".flac", ".m4a", ".aac"},  # 纯音轨
    # ── 非影视内容类素材:仅登记 + name/tags 检索,不做 VLM 画面描述(不进 VISUAL_KINDS) ──
    "vector": {".ai", ".eps", ".cdr", ".emf", ".wmf"},                                                # 矢量(svg 归 images)
    "model3d": {".glb", ".gltf", ".obj", ".fbx", ".blend", ".dae", ".3ds", ".stl", ".ply"},           # 三维模型
    "project": {".aep", ".prproj", ".psd", ".psb", ".mogrt", ".fcpxml", ".drp", ".sesx"},             # 工程/模板
    "font": {".ttf", ".otf", ".woff", ".woff2", ".eot"},                                              # 字体
}


# ---------- 内容形式分类体系(多层级树,主轴) ----------
# 对齐影视/短视频/动画行业最佳实践(B站 60+ 子分区纯树、动画风格六类、AI 视频 42 风格):
# 按「制作方式 / 内容形式」分,而非文件媒体类型(图片/视频…)。
# 结构:一级分组(L1)→ 二级子类(L2,可选)→ 三级叶子(leaf id 存素材)。
#   值可以是 字符串(叶子 label) 或 字典(继续下钻)。例:
#     "live": { "live_talk": { "live_talk_solo": "单人口播", ... }, "live_interview": "采访" }
#   叶子归档素材;中间节点(如 live_talk)亦可作「未细分」归类值。
# 素材存最细 leaf(form 字段);上层分组由树推导。交叉维度(题材/用途)用独立多选标签,见 TOPICS/USAGES。
# 主轴 = 内容形式 / 制作方式(每个素材唯一归属一个 leaf,符合 DAM 互斥原则)。
# 维度边界(避免与题材/用途/技术重叠、避免双计数):
#   · 实拍底                → live
#   · 手绘 / 软件 2D        → anim2d
#   · 渲染 3D(非动漫风格)   → anim3d
#   · 动漫(日式/二次元风格,跨 2D/3D) → anime
#   · 定格                  → stop
#   · 纯 AI 模型生成(跨风格)→ ai
#   · 实拍/手绘/渲染中「用 AI 辅助」的,仍归其形式类(AI 是技术手段,不重复建类)
#   · 动漫是「风格」维度,与制作方式并存(行业惯例);边界:动漫=日式/二次元角色风格,
#     anim3d 的卡通3D 若非动漫角色(如产品演示)归 anim3d,动漫角色 3D 归 anime_3d
FORM_TAXONOMY = {
    "live": {                       # 真人实拍
        "live_talk": {              # 口播/解说
            "live_talk_solo": "单人口播",
            "live_talk_dialogue": "对话/双人",
            "live_vo": "画外音/旁白",
        },
        "live_vlog": {              # 生活记录
            "live_vlog_vlog": "Vlog/生活记录",
            "live_daily": "日常片段",
        },
        "live_interview": "采访/访谈",
        "live_story": {             # 剧情/故事
            "live_story_clip": "剧情片段",
            "live_sitcom": "情景剧/短剧",
        },
        "live_broll": {             # 空镜/B-roll
            "live_broll_nature": "自然风光",
            "live_broll_city": "城市街景",
            "live_broll_industry": "工业科技",
            "live_broll_weather": "天气时段",
        },
        "live_fx": "实拍特效/绿幕/合成素材",
        "live_ai": "真人+AI(换脸/修复/扩图)",   # 实拍底 + AI 后期
    },
    "anim2d": {                     # 2D 动画
        "flat2d": "扁平/极简",
        "mg2d": {                   # 动态图形MG
            "mg2d_title": "片头/转场",
            "mg2d_data": "数据/图表",
        },
        "hand2d": "手绘/原画",
        "comic2d": "条漫/插画/信息图",
    },
    "anim3d": {                     # 3D 动画(非动漫风格)
        "cgi3d": "写实CGI/渲染",
        "toon3d": "风格化/卡通3D(非动漫)",
        "product3d": {              # 产品/工业
            "product3d_show": "产品演示",
            "product3d_arch": "建筑/室内",
        },
        "vfx3d": "粒子/流体/特效",
    },
    "anime": {                      # 动漫(日式/二次元风格,跨 2D/3D)
        "anime_jp": "日式2D动漫",
        "anime_cn": "国漫/中式动漫",
        "anime_3d": "3D动漫(角色)",
        "anime_manga": "漫画/插画风",
    },
    "ai": {                         # AI 生成(模型原生生成,跨风格)
        "ai_txt2vid": "文生/图生视频",
        "ai_img": "AI绘画/图像",
        "ai_digital": "AI数字人/虚拟人",
        "ai_scene": "AI场景/特效/材质",
        "ai_anime": "AI动漫/漫剧",
    },
    "stop": {                       # 定格动画
        "stop_clay": "粘土/木偶",
        "stop_obj": "实物/剪纸/像素",
    },
    "other": {"other": "其他"},
}
FORM_GROUP_LABELS = {
    "live": "真人实拍", "anim2d": "2D 动画", "anim3d": "3D 动画",
    "anime": "动漫", "ai": "AI 生成", "stop": "定格动画", "other": "其他",
}
FORM_GROUP_LABELS_EN = {
    "live": "Live Action", "anim2d": "2D Animation", "anim3d": "3D Animation",
    "anime": "Anime", "ai": "AI Generated", "stop": "Stop Motion", "other": "Other",
}
# 二级子类展示名(中间节点无独立 label,用此表;叶子用其字符串值)
FORM_SUBGROUP_LABELS = {
    "live_talk": "口播/解说",
    "live_vlog": "生活记录",
    "live_story": "剧情/故事",
    "live_broll": "空镜/B-roll",
    "mg2d": "动态图形MG",
    "product3d": "产品/工业",
}
FORM_SUBGROUP_LABELS_EN = {
    "live_talk": "Talk / Commentary",
    "live_vlog": "Vlog / Life",
    "live_story": "Drama / Story",
    "live_broll": "B-roll / Establishing",
    "mg2d": "Motion Graphics",
    "product3d": "Product / Industrial",
}
# 叶子展示名英文(叶子 label 存在 FORM_TAXONOMY 的值里,此处仅补英文)
FORM_LEAF_LABELS_EN = {
    "live_talk_solo": "Solo Talking Head", "live_talk_dialogue": "Dialogue / Two-person",
    "live_vo": "Voice-over / Narration", "live_vlog_vlog": "Vlog / Lifestyle",
    "live_daily": "Daily Moments", "live_interview": "Interview",
    "live_story_clip": "Drama Clip", "live_sitcom": "Sitcom / Short Drama",
    "live_broll_nature": "Nature Scenery", "live_broll_city": "City Streets",
    "live_broll_industry": "Industry / Tech", "live_broll_weather": "Weather / Time of Day",
    "live_fx": "Live VFX / Green Screen / Composite",
    "live_ai": "Live + AI (Face Swap / Restore / Outpaint)",
    "flat2d": "Flat / Minimalist", "mg2d_title": "Title / Transition",
    "mg2d_data": "Data / Charts", "hand2d": "Hand-drawn / Original Art",
    "comic2d": "Comic / Illustration / Infographic",
    "cgi3d": "Photoreal CGI / Render",
    "toon3d": "Stylized / Toon 3D (non-anime)",
    "product3d_show": "Product Demo", "product3d_arch": "Architecture / Interior",
    "vfx3d": "Particles / Fluid / VFX",
    "anime_jp": "Japanese 2D Anime", "anime_cn": "Chinese Anime / Donghua",
    "anime_3d": "3D Anime (Character)", "anime_manga": "Manga / Illustration Style",
    "ai_txt2vid": "Text/Image-to-Video", "ai_img": "AI Painting / Image",
    "ai_digital": "AI Digital Human / Virtual Human",
    "ai_scene": "AI Scene / Effects / Material", "ai_anime": "AI Anime / Comic Drama",
    "stop_clay": "Clay / Puppet", "stop_obj": "Object / Paper-cut / Pixel",
    "other": "Other",
}


def _iter_form_leaves(node):
    """递归产出 (leaf_id, label)。"""
    for k, v in node.items():
        if isinstance(v, dict):
            yield from _iter_form_leaves(v)
        else:
            yield (k, v)


ALL_FORMS = [lid for _g in FORM_TAXONOMY.values() for lid, _ in _iter_form_leaves(_g)]


def form_group(form_id):
    """给定 leaf id 返回其一级分组(用于统计);无效/未归类返回 'other'。"""
    for g, node in FORM_TAXONOMY.items():
        if any(lid == form_id for lid, _ in _iter_form_leaves(node)):
            return g
    return "other"


def _collect_form_ids(node):
    """子树内所有可作为 form 的节点 id(含中间节点与叶子)。"""
    ids = []
    for nid, val in node.items():
        ids.append(nid)
        if isinstance(val, dict):
            ids.extend(_collect_form_ids(val))
    return ids


# node id → 其子树全部 id(含自身);前端「选父即选全部后代」筛选匹配用。
# 必须保序去重:当 group id 与其叶子 id 同名(如 "other": {"other": "其他"})时,
# [_g] + _collect_form_ids(_node) 会出现重复 id,前端按此列表累加 stats.forms 会把
# 计数翻倍(15 → 30,表现为 facet「其他 30」)。去重不影响 includes 式的后代匹配语义。
def _uniq(seq):
    return list(dict.fromkeys(seq))


FORM_DESCENDANTS: dict[str, list[str]] = {}
for _g, _node in FORM_TAXONOMY.items():
    FORM_DESCENDANTS[_g] = _uniq([_g] + _collect_form_ids(_node))
    for _nid, _val in _node.items():
        if isinstance(_val, dict):
            FORM_DESCENDANTS[_nid] = _uniq([_nid] + _collect_form_ids(_val))


# 上传表单用:扁平 [id, "L1 › L2 › L3"] 选项(中间节点可作未细分归类值);中英文各一份
FORM_OPTIONS: list[tuple[str, str]] = []
FORM_OPTIONS_EN: list[tuple[str, str]] = []
def _build_form_options(node, path_zh, path_en):
    for _nid, _val in node.items():
        if isinstance(_val, dict):
            _sub_zh = FORM_SUBGROUP_LABELS.get(_nid, _nid)
            _sub_en = FORM_SUBGROUP_LABELS_EN.get(_nid, _sub_zh)
            FORM_OPTIONS.append((_nid, " › ".join(path_zh + [_sub_zh])))
            FORM_OPTIONS_EN.append((_nid, " › ".join(path_en + [_sub_en])))
            _build_form_options(_val, path_zh + [_sub_zh], path_en + [_sub_en])
        else:
            FORM_OPTIONS.append((_nid, " › ".join(path_zh + [_val])))
            FORM_OPTIONS_EN.append((_nid, " › ".join(path_en + [FORM_LEAF_LABELS_EN.get(_nid, _val)])))


for _g, _node in FORM_TAXONOMY.items():
    _gl = FORM_GROUP_LABELS.get(_g, _g)
    _gle = FORM_GROUP_LABELS_EN.get(_g, _gl)
    _build_form_options(_node, [_gl], [_gle])

# 防御:确保 form_options 的 id 唯一(组/叶子命名空间冲突会在导入期立即暴露)
assert len({_i for _i, _ in FORM_OPTIONS}) == len(FORM_OPTIONS), \
    "FORM_TAXONOMY 存在重复 id(组与叶子命名冲突),请检查"
# 防御:每个叶子都要有英文标签(否则英文模式会漏成中文,破坏多语言一致性)
_missing_leaf_en = [lid for lid in ALL_FORMS if lid not in FORM_LEAF_LABELS_EN]
assert not _missing_leaf_en, \
    f"以下 form 叶子缺英文标签(FORM_LEAF_LABELS_EN): {_missing_leaf_en}"


# 题材(多选标签,独立于形式树;短视频三层结构的「底层标签」)
TOPICS_EN = {"美食": "Food", "美妆": "Beauty", "穿搭": "Fashion", "剧情": "Drama",
             "知识": "Knowledge", "搞笑": "Comedy", "游戏": "Gaming", "旅行": "Travel",
             "萌宠": "Pets", "情感": "Emotion", "汽车": "Auto", "母婴": "Baby",
             "运动": "Sports", "财经": "Finance", "教育": "Education", "科技": "Tech",
             "音乐": "Music", "舞蹈": "Dance", "影视": "Film/TV", "二次元": "ACG"}

# 题材结构化分组(避免扁平 20 项太杂;前端按「组 → 叶子」渲染并聚合计数)
TOPIC_TAXONOMY = {
    "生活方式": ["美食", "萌宠", "母婴", "情感"],
    "时尚美妆": ["美妆", "穿搭"],
    "知识教育": ["知识", "教育", "财经", "科技"],
    "影视娱乐": ["影视", "搞笑", "音乐", "舞蹈"],
    "游戏二次元": ["游戏", "二次元"],
    "出行运动": ["旅行", "汽车", "运动"],
    "剧情故事": ["剧情"],
}
TOPIC_GROUP_EN = {
    "生活方式": "Lifestyle", "时尚美妆": "Style & Beauty", "知识教育": "Knowledge & Edu",
    "影视娱乐": "Film & Entertainment", "游戏二次元": "Gaming & ACG",
    "出行运动": "Travel & Sports", "剧情故事": "Story",
}
# 扁平 leaf 列表(统计/上传兼容):保持原有 20 项全集
TOPICS = [t for _g, _leaves in TOPIC_TAXONOMY.items() for t in _leaves]
TOPIC_DESCENDANTS = {_g: list(_leaves) for _g, _leaves in TOPIC_TAXONOMY.items()}
# 用途(多选标签)
USAGES = ["短视频", "短剧", "影视", "公司宣传", "广告", "课程", "直播", "纪录片"]
USAGES_EN = {"短视频": "Short Video", "短剧": "Short Drama", "影视": "Film/TV",
             "公司宣传": "Corporate", "广告": "Ad", "课程": "Course",
             "直播": "Live", "纪录片": "Documentary"}


def init_hub():
    """创建标准目录结构并初始化数据库。幂等。"""
    for d in [MATERIALS, INGEST, TRASH, INDEX_DIR, OCR_DIR, VISUAL_DIR, ASR_DIR, SHOT_DIR, PHASH_DIR, STATIC]:
        os.makedirs(d, exist_ok=True)
    for k in list(KINDS) + ["other"]:
        os.makedirs(os.path.join(MATERIALS, k), exist_ok=True)
    _init_db()


def probe_has_audio(path, timeout=20):
    """True when the file has at least one audio stream (ffprobe preferred).

    Fail-open → True（探测失败仍归 videos，避免误丢进无声）。
    """
    if not path or not os.path.isfile(path):
        return True
    exe = _ffprobe_path()
    flags = 0x08000000 if os.name == "nt" else 0
    if exe:
        try:
            p = _run_ffmpeg_safe(
                [
                    exe, "-v", "error", "-select_streams", "a",
                    "-show_entries", "stream=codec_type",
                    "-of", "csv=p=0", path,
                ],
                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                timeout=timeout, creationflags=flags,
            )
            out = (p.stdout or b"").decode("utf-8", "ignore").strip()
            if out:
                return True
            # empty stdout with exit 0 → no audio streams
            if p.returncode == 0:
                return False
        except Exception:
            pass
    # Fallback: ffmpeg -i stderr scan
    ff = ffmpeg_path()
    if not ff:
        return True
    try:
        p = _run_ffmpeg_safe(
            [ff, "-i", path],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
            timeout=timeout, creationflags=flags,
        )
        err = (p.stderr or b"").decode("utf-8", "ignore").lower()
        if re.search(r"audio:\s*\w+", err) or re.search(
            r"stream\s+#\d+:\d+.*?\baudio\b", err
        ):
            return True
        if re.search(r"video:\s*\w+", err) or re.search(
            r"stream\s+#\d+:\d+.*?\bvideo\b", err
        ):
            return False
    except Exception:
        return True
    return True


def is_physical_clip_path(path):
    """SP 交付切片: media/clips/range_XX.mp4（逻辑镜头仍只在 shots sidecar）。"""
    low = (path or "").replace("\\", "/").lower()
    base = os.path.basename(low)
    if "/media/clips/" in low:
        return True
    if re.match(r"range_\d+\.(mp4|mkv|mov|webm)$", base):
        return True
    return False


def load_clip_timecodes(path):
    """从同目录 clips_meta.json 取该切片在母版上的 (t_start, t_end)；没有则 (None, None)。"""
    if not path:
        return None, None
    meta_path = os.path.join(os.path.dirname(path), "clips_meta.json")
    if not os.path.isfile(meta_path):
        return None, None
    try:
        with open(meta_path, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
    except Exception:
        return None, None
    spans = data.get("spans") if isinstance(data, dict) else None
    if not isinstance(spans, list):
        return None, None
    base = os.path.basename(path)
    for row in spans:
        if not isinstance(row, dict):
            continue
        if (row.get("file") or "") != base:
            continue
        try:
            return float(row["start"]), float(row["end"])
        except (KeyError, TypeError, ValueError):
            return None, None
    return None, None


def relation_tags(parent_id=None, t_start=None, t_end=None):
    """母版–子件关系标签: parent: + 可选时间码(物理 clip 用)。

    不再双写 from:(与 parent: 同义,面板易混淆);读路径仍识别旧 from:。"""
    tags = []
    pid = (parent_id or "").strip()
    if pid:
        tags.append("parent:" + pid)
    if t_start is not None and t_end is not None:
        try:
            tags.append("t_start:%.3f" % float(t_start))
            tags.append("t_end:%.3f" % float(t_end))
        except (TypeError, ValueError):
            pass
    return tags


def inherit_parent_context_tags(parent_id):
    """子件继承母版上下文: sp / job: / 平台名(便于 job_checkup 同筛)。"""
    m = get_material(parent_id) if parent_id else None
    if not m:
        return []
    out = []
    for t in _material_tag_set(m):
        if t == "sp" or t.startswith("job:") or t in (
            "bilibili", "youtube", "upload", "sp",
        ):
            out.append(t)
    return out


def _material_tag_set(m_or_tags):
    if isinstance(m_or_tags, dict):
        raw = m_or_tags.get("tags") or ""
    elif isinstance(m_or_tags, (set, list, tuple)):
        return {str(t).strip() for t in m_or_tags if str(t).strip()}
    else:
        raw = m_or_tags or ""
    return {t.strip() for t in raw.split(",") if t.strip()}


def is_role_clip(m_or_tags):
    return "role:clip" in _material_tag_set(m_or_tags)


def is_role_master(m_or_tags):
    tags = _material_tag_set(m_or_tags)
    return "role:master" in tags and "role:clip" not in tags


def coerce_role_tags(tags_csv, *, kind=None, path=None):
    """互斥整理 role:：clip 与 master 不同时存在；非 clip 的 videos 补 role:master。"""
    parts = [t.strip() for t in (tags_csv or "").split(",") if t.strip()]
    tags = set(parts)
    path_is_clip = bool(path) and is_physical_clip_path(path)
    if path_is_clip or "role:clip" in tags or "type:clip" in tags:
        tags.add("role:clip")
        tags.add("type:clip")
        tags.discard("role:master")
        tags.discard("role:picture")
    elif (kind or "") == "videos" or "role:picture" in tags:
        if "role:clip" not in tags:
            tags.add("role:master")
            if "has_audio:0" not in tags:
                tags.add("role:picture")
    out = []
    seen = set()
    for t in parts:
        if t not in tags or t in seen:
            continue
        out.append(t)
        seen.add(t)
    for t in ("role:master", "role:picture", "role:clip", "type:clip"):
        if t in tags and t not in seen:
            out.append(t)
            seen.add(t)
    for t in sorted(tags):
        if t not in seen:
            out.append(t)
            seen.add(t)
    return ",".join(out)


def media_facet_tags(path, kind=None, existing_tags=None):
    """DAM 面标签: master / clip / silent-picture / audio-stem + 子类型分面(type:gif/raw/subs/translate)。

    四层模型(方案 A): 母版文件 + shots 逻辑切片 + silent/audio 组件 + 可选物理 clip。
    物理切片路径 → role:clip(不当 master); 有声源片 → role:master+role:picture。
    原片/GIF/字幕 不再是独立 kind,而是 images/docs 的子分面 type:raw/type:gif/type:subs。
    静音画面 = videos + has_audio:0(由 demux 拆出的组件另加 role:silent-picture)。
    翻译产物(JSON 且带 type:media)→ type:translate,从「数据/代码」中拆出。
    """
    kind = kind or classify(path)
    ext = os.path.splitext(path or "")[1].lower()
    name = os.path.basename(path or "").lower()
    existing = set()
    if isinstance(existing_tags, str):
        existing = {t.strip() for t in existing_tags.split(",") if t.strip()}
    elif existing_tags:
        existing = {str(t).strip() for t in existing_tags if str(t).strip()}
    tags = []
    if kind == "videos":
        has = probe_has_audio(path)
        if is_physical_clip_path(path):
            tags.extend(["role:clip", "type:clip"])
            tags.append("has_audio:1" if has else "has_audio:0")
            t0, t1 = load_clip_timecodes(path)
            tags.extend(relation_tags(t_start=t0, t_end=t1))
        else:
            tags.extend(["role:master", "role:picture"])
            tags.append("has_audio:1" if has else "has_audio:0")
    elif kind == "images":
        if ext == ".gif":
            tags.append("type:gif")
        if ext in RAW_EXTS:
            tags.append("type:raw")
    elif kind == "docs":
        t = DOC_TYPE_BY_EXT.get(ext)
        if t:
            # 只认真正的翻译质检报告 translate_qa_<lang>.json。
            # 旧规则「media/ 下任意 JSON + type:media → type:translate」把
            # fetch_meta / pack_manifest / glossary 等元数据全标成译文,已废弃。
            if (t == "type:data" and ext == ".json"
                    and name.startswith("translate_qa_") and "type:media" in existing):
                tags.append("type:translate")
            else:
                tags.append(t)
    elif kind == "audio":
        tags.append("role:audio-stem")
        tags.append("has_audio:1")
        if "16k" in name or name.startswith("full_16k"):
            tags.append("asr")
    return tags


def _merge_tag_csv(old, extra):
    parts = [t.strip() for t in (old or "").split(",") if t.strip()]
    # 历史 bug:调用方把逗号字符串当 list 传进来时会被逐字符迭代,
    # 写出 r,o,l,e,: 之类的单字符脏标签。统一收口成列表再合并。
    if isinstance(extra, str):
        extra = extra.split(",")
    for t in extra or []:
        t = str(t or "").strip()
        if t and t not in parts:
            parts.append(t)
    return ",".join(parts)


def reconcile_audio_facets(tags_csv, has_audio):
    """按实测音轨归一互斥面标签（同名成品原地重制时必用）。

    流水线会在同一路径上把无声成品重制为带声成品；旧索引的 ``has_audio:0`` /
    ``role:silent-picture`` 若只走「只增不删」的标签合并，就会与新的
    ``has_audio:1`` 并存，面板一直挂着「静音」徽章。
    """
    parts = [t.strip() for t in (tags_csv or "").split(",") if t.strip()]
    want = "has_audio:1" if has_audio else "has_audio:0"
    drop = {"has_audio:0", "has_audio:1"} - {want}
    if has_audio:
        drop.add("role:silent-picture")  # 不再是 demux 拆出的静音画面组件
    out = [t for t in parts if t not in drop]
    if want not in out:
        out.append(want)
    return ",".join(out)


def _masters_by_job(all_ms=None):
    """job: → 最佳母版 id(优先 role:master)。"""
    all_ms = all_ms if all_ms is not None else all_materials()
    best = {}
    for x in all_ms:
        if x.get("kind") != "videos" or is_role_clip(x):
            continue
        xt = _material_tag_set(x)
        if "role:silent-picture" in xt:   # 静音组件不是母版
            continue
        for t in xt:
            if not t.startswith("job:"):
                continue
            cur = best.get(t)
            if cur is None or "role:master" in xt:
                best[t] = x["id"]
    return best


def _video_stem_index(all_ms=None):
    """文件名 stem → 母版 id(非 clip 的 videos)。"""
    all_ms = all_ms if all_ms is not None else all_materials()
    by_stem = {}
    for x in all_ms:
        if x.get("kind") != "videos" or is_role_clip(x):
            continue
        if "role:silent-picture" in _material_tag_set(x):   # 静音组件不是母版
            continue
        stem = os.path.splitext(x.get("name") or "")[0].lower()
        if stem:
            by_stem[stem] = x["id"]
    return by_stem


def _component_stem(name):
    stem = os.path.splitext(name or "")[0].lower()
    for suffix in ("_silent", "_track", "_audio", "_stem"):
        if stem.endswith(suffix):
            return stem[: -len(suffix)]
    return stem


def link_clip_parents(*, mids=None, limit=0):
    """给 role:clip 且缺 parent: 的条目补 parent:<同 job 母版 id>。

    传入 mids 时:处理这些 id 及其同 job 下缺 parent 的 clip。
    返回 {scanned, linked, skipped}。
    """
    all_ms = all_materials()
    masters_by_job = _masters_by_job(all_ms)
    mid_set = set(mids or [])
    jobs = set()
    if mid_set:
        for m in all_ms:
            if m["id"] not in mid_set:
                continue
            for t in _material_tag_set(m):
                if t.startswith("job:"):
                    jobs.add(t)
    rows = []
    for m in all_ms:
        if not is_role_clip(m):
            continue
        if mid_set:
            tags = _material_tag_set(m)
            same_job = bool(jobs and any(j in tags for j in jobs))
            if m["id"] not in mid_set and not same_job:
                continue
        rows.append(m)
    scanned = linked = skipped = 0
    for m in rows:
        if limit and scanned >= limit:
            break
        scanned += 1
        tags = _material_tag_set(m)
        if any(t.startswith("parent:") for t in tags):
            skipped += 1
            continue
        job = next((t for t in tags if t.startswith("job:")), "")
        mid = masters_by_job.get(job) if job else None
        if not mid:
            skipped += 1
            continue
        _update_material(
            m["id"],
            tags=_merge_tag_csv(
                m.get("tags"),
                relation_tags(mid) + inherit_parent_context_tags(mid),
            ),
        )
        linked += 1
    return {"scanned": scanned, "linked": linked, "skipped": skipped}


def link_component_parents(*, limit=0):
    """给 silent/audio 缺 parent: 的组件回挂母版(可读旧 from: / 文件名 stem / 同 job)。"""
    all_ms = all_materials()
    by_stem = _video_stem_index(all_ms)
    masters_by_job = _masters_by_job(all_ms)
    scanned = linked = skipped = 0
    for m in all_ms:
        # 组件 = 静音画面(role:silent-picture, 现在 kind 仍是 videos)或纯音轨(audio)
        if m.get("kind") not in ("videos", "audio"):
            continue
        if m.get("kind") == "videos" and "role:silent-picture" not in _material_tag_set(m):
            continue
        if limit and scanned >= limit:
            break
        scanned += 1
        tags = _material_tag_set(m)
        if any(t.startswith("parent:") for t in tags):
            pid = next(t[7:] for t in tags if t.startswith("parent:"))
            need = list(inherit_parent_context_tags(pid))
            if "demux" not in tags and (m.get("source") or "").startswith("demux"):
                need.append("demux")
            # 只补缺失项
            need = [t for t in need if t not in tags]
            if need:
                _update_material(m["id"], tags=_merge_tag_csv(m.get("tags"), need))
                linked += 1
            else:
                skipped += 1
            continue
        pid = ""
        fr = next((t[5:] for t in tags if t.startswith("from:")), "")
        if fr and get_material(fr):
            pid = fr
        if not pid:
            pid = by_stem.get(_component_stem(m.get("name") or "")) or ""
        if not pid:
            job = next((t for t in tags if t.startswith("job:")), "")
            if job:
                pid = masters_by_job.get(job) or ""
        if not pid:
            skipped += 1
            continue
        extra = list(relation_tags(pid)) + inherit_parent_context_tags(pid)
        name_l = (m.get("name") or "").lower()
        if "demux" not in tags and (
            name_l.endswith("_silent.mp4")
            or name_l.endswith("_track.wav")
            or (m.get("source") or "").startswith("demux")
        ):
            extra.insert(0, "demux")
        # 已有 parent 但缺 job: 时也补上下文
        _update_material(m["id"], tags=_merge_tag_csv(m.get("tags"), extra))
        linked += 1
    return {"scanned": scanned, "linked": linked, "skipped": skipped}


def link_relation_parents(*, mids=None, limit=0):
    """方案 A 关系回填:物理 clip + silent/audio 组件 → parent:。"""
    a = link_clip_parents(mids=mids, limit=limit)
    b = link_component_parents(limit=limit)
    return {
        "clips": a,
        "components": b,
        "linked": a.get("linked", 0) + b.get("linked", 0),
    }


def classify(path):
    """扩展名初分；视频容器统一归 videos（音轨有无是 has_audio 分面，非 kind）。"""
    ext = os.path.splitext(path)[1].lower()
    if ext in VIDEO_EXTS:
        return "videos"
    for k, exts in KINDS.items():
        if ext in exts:
            return k
    return "other"


def reclassify_video_audio_kinds(limit=0):
    """对已入库的视频容器重新探测音轨,刷新 has_audio:0/1 分面(不再改 kind)。

    旧版 silent kind 由 migrate_legacy_kinds() 统一迁到 videos + role:silent-picture。
    """
    con = _con()
    con.row_factory = sqlite3.Row
    rows = con.execute(
        "SELECT id, kind, location, external_path, rel_path FROM materials "
        "WHERE kind IN ('videos','audio') OR ext IN ('.mp4','.mkv','.mov','.avi','.webm','.m4v','.flv','.ts')"
    ).fetchall()
    con.close()
    changed = {"retagged": 0, "restat": 0, "skipped": 0, "missing": 0}
    n = 0
    for r in rows:
        if limit and n >= limit:
            break
        n += 1
        p = r["external_path"] if (r["location"] or "") == "external" else None
        if not p:
            rp = r["rel_path"] or ""
            p = rp if os.path.isabs(rp) else os.path.join(HUB, rp)
        if not p or not os.path.isfile(p):
            changed["missing"] += 1
            continue
        want = classify(p)
        cur = get_material(r["id"])
        fields = {}
        # 同名成品可能被流水线原地重制（无声→带声）：size 变了就同步刷新
        # size/sha256，否则去重/交付/校验仍按旧文件走。
        try:
            st = os.stat(p)
            if cur and int(cur.get("size") or 0) != st.st_size:
                fields["size"] = st.st_size
                fields["sha256"] = compute_sha256(p)
        except OSError:
            pass
        extra = media_facet_tags(p, want)
        merged = _merge_tag_csv(cur.get("tags") if cur else "", extra)
        probe = next((t for t in extra if t.startswith("has_audio:")), "")
        if probe:
            merged = reconcile_audio_facets(merged, probe == "has_audio:1")
        merged = coerce_role_tags(merged, kind=want, path=p)
        if cur and merged != (cur.get("tags") or ""):
            fields["tags"] = merged
            fields["kind"] = want
        if fields:
            _update_material(r["id"], **fields)
        if "tags" in fields:
            changed["retagged"] += 1
        elif fields:
            changed["restat"] += 1
        else:
            changed["skipped"] += 1
    return changed


def migrate_legacy_kinds():
    """把旧版一级 kind(silent/anim/raw/subs)迁到规范 kind + 子分面标签。幂等。

    silent → videos + role:silent-picture + has_audio:0
    anim   → images  + type:gif
    raw    → images  + type:raw
    subs   → docs    + type:subs
    之后建议再跑 apply_media_facet_tags() 归一角色面。
    """
    con = _con()
    con.row_factory = sqlite3.Row
    mapping = [
        ("silent", "videos", ["role:silent-picture", "has_audio:0"]),
        ("anim",   "images", ["type:gif"]),
        ("raw",    "images", ["type:raw"]),
        ("subs",   "docs",   ["type:subs"]),
    ]
    changed = {}
    for old, new, extra in mapping:
        rows = con.execute(
            "SELECT id, tags FROM materials WHERE kind=?", (old,)
        ).fetchall()
        c = 0
        for r in rows:
            tags = _merge_tag_csv(r["tags"], extra)
            con.execute(
                "UPDATE materials SET kind=?, tags=? WHERE id=?",
                (new, tags, r["id"]),
            )
            c += 1
        changed[old] = c
    con.commit()
    con.close()
    return changed


def kind_subfacets(ms=None):
    """各规范类型的子分面计数(供前端在类型下展示子筛选 chips)。

    ms 可选:传入已载入的全量列表,避免同一请求内重复全表扫描(/api/stats)。
    """
    # (parent kind, facet tag, ...) —— 只统计对产品有意义的子分面
    facets = {
        "videos": ["has_audio:0"],
        "images": ["type:gif", "type:raw"],
        "docs": sorted(set(DOC_TYPE_BY_EXT.values()) | {"type:translate"}),
    }
    ms = all_materials() if ms is None else ms
    out = {}
    for parent, tags in facets.items():
        counts = {t: 0 for t in tags}
        for m in ms:
            if m.get("kind") != parent:
                continue
            mt = _material_tag_set(m)
            for t in tags:
                if t in mt:
                    counts[t] += 1
        out[parent] = counts
    return out


def apply_media_facet_tags(limit=0):
    """给已入库素材补 DAM 面标签(角色 + 子分面),不改变 kind。"""
    con = _con()
    con.row_factory = sqlite3.Row
    rows = con.execute(
        "SELECT id, kind, location, external_path, rel_path, tags FROM materials"
    ).fetchall()
    con.close()
    n = patched = 0
    for r in rows:
        if limit and n >= limit:
            break
        n += 1
        kind = r["kind"]
        if kind not in ("videos", "audio", "images", "docs"):
            continue
        p = r["external_path"] if (r["location"] or "") == "external" else None
        if not p:
            rp = r["rel_path"] or ""
            p = rp if os.path.isabs(rp) else os.path.join(HUB, rp)
        # 路径缺失时仍可按 kind 补角色面(不依赖磁盘)
        if kind == "docs":
            # 文档子类型仅依赖扩展名(翻译 JSON 另看已有标签 type:media),无需磁盘存在
            extra = media_facet_tags(p, kind, r["tags"])
        elif p and os.path.isfile(p):
            extra = media_facet_tags(p, kind)
        elif kind == "videos":
            extra = ["role:master", "role:picture", "has_audio:1"]
        elif kind == "audio":
            extra = ["role:audio-stem", "has_audio:1"]
        else:
            continue
        base = r["tags"] or ""
        # 翻译 JSON:type:translate 与 type:data 互斥,去掉旧 type:data
        if "type:translate" in extra and "type:data" in [t.strip() for t in base.split(",")]:
            base = ",".join(t for t in base.split(",") if t.strip() and t.strip() != "type:data")
        merged = coerce_role_tags(
            _merge_tag_csv(base, extra), kind=kind, path=p if p and os.path.isfile(p) else None
        )
        if merged != (r["tags"] or ""):
            _update_material(r["id"], tags=merged)
            patched += 1
    return {"scanned": n, "patched": patched}


def compute_sha256(path, chunk=1 << 20):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def sanitize_name(name):
    """命名规范化:非字母数字/中文/连字符统一为 -,折叠重复,截断。"""
    base, ext = os.path.splitext(name)
    base = re.sub(r"[^\w一-鿿\-]+", "-", base.strip(), flags=re.UNICODE)
    base = re.sub(r"-+", "-", base).strip("-")
    if not base:
        base = "file"
    return base[:80] + ext.lower()


# ---------- 数据库 ----------
# 数据代际计数器:任何改变素材集合/索引的写操作都 bump 它,供检索/统计缓存即时失效,
# 避免「删了 12 张图、列表还缓存着旧结果」这类不一致(对齐 2025 SQLite 缓存最佳实践)。
HUB_GENERATION = 0


def hub_generation():
    """供跨模块读取当前代际。

    注意:`from core import HUB_GENERATION` 是按值绑定,bump 后外部模块读到的是旧值,
    缓存永远不会失效。跨模块一律走这个函数取实时值。
    """
    return HUB_GENERATION


def bump_generation():
    global HUB_GENERATION
    HUB_GENERATION += 1


def _con():
    con = sqlite3.connect(INDEX_DB)
    # 2025 SQLite 高性能实践:WAL(读写并发,不再全库串行锁)+ busy_timeout(避免
    # ThreadingHTTPServer 多线程抢写报 database is locked)+ synchronous=NORMAL(WAL 下安全且更快)。
    try:
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA busy_timeout=5000")
        con.execute("PRAGMA synchronous=NORMAL")
    except sqlite3.OperationalError:
        pass
    return con


def _init_db():
    os.makedirs(INDEX_DIR, exist_ok=True)
    con = _con()
    con.execute(
        """CREATE TABLE IF NOT EXISTS materials(
            id TEXT PRIMARY KEY,
            kind TEXT,
            ext TEXT,
            name TEXT,
            rel_path TEXT,
            size INTEGER,
            sha256 TEXT,
            tags TEXT,
            description TEXT,
            source TEXT,
            orig_name TEXT,
            created_at TEXT
        )"""
    )
    con.execute("CREATE INDEX IF NOT EXISTS idx_sha ON materials(sha256)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_kind ON materials(kind)")
    # 高频排序/筛选列补索引:created_at(ORDER BY 倒序)、name(按名排序)、
    # location(external 巡检)、(kind,tags) 组合过滤。原表只有 sha/kind 两索引,
    # all_materials 的 ORDER BY created_at 此前是全表扫描+Python 排序。
    con.execute("CREATE INDEX IF NOT EXISTS idx_created ON materials(created_at)")
    con.execute("CREATE INDEX IF NOT EXISTS idx_name ON materials(name)")
    # idx_location 依赖下面 ALTER 补的 location 列，必须等列存在后再建：
    # 全新空库若在此处就建索引会抛 "no such column: location"。
    con.execute("CREATE INDEX IF NOT EXISTS idx_kind_tags ON materials(kind, tags)")
    try:
        con.execute("ANALYZE")   # 刷新查询规划器统计,让新索引被选中
    except sqlite3.OperationalError:
        pass
    # 语义索引:向量以 float32 BLOB 存库,sig 用于检测文档文本变化(增量重建)
    con.execute(
        """CREATE TABLE IF NOT EXISTS embeddings(
            mid TEXT PRIMARY KEY,
            model TEXT,
            dim INTEGER,
            sig TEXT,
            vec BLOB,
            updated_at TEXT
        )"""
    )
    # 图像 CLIP 向量(与文本 embeddings 分表;model 形如 ViT-B-32/openai)
    con.execute(
        """CREATE TABLE IF NOT EXISTS image_embeddings(
            mid TEXT PRIMARY KEY,
            model TEXT,
            dim INTEGER,
            sig TEXT,
            vec BLOB,
            updated_at TEXT
        )"""
    )
    # 帧级 CLIP 向量(通道 B:视频多帧;主键 (mid,idx);以文搜帧时用各帧最大值召回)
    con.execute(
        """CREATE TABLE IF NOT EXISTS clip_frame_embeddings(
            mid TEXT,
            idx INTEGER,
            model TEXT,
            dim INTEGER,
            sig TEXT,
            vec BLOB,
            updated_at TEXT,
            PRIMARY KEY (mid, idx)
        )"""
    )
    for col, ddl in [("location", "TEXT DEFAULT 'internal'"),
                     ("external_path", "TEXT DEFAULT ''"),
                     ("ai_tags", "TEXT DEFAULT ''"),
                     ("form", "TEXT DEFAULT ''"),       # 内容形式 leaf id(多层级树最细节点)
                     ("topics", "TEXT DEFAULT ''"),     # 题材(多选标签,逗号分隔)
                     ("usage", "TEXT DEFAULT ''")]:     # 用途(多选标签,逗号分隔)
        try:
            con.execute(f"ALTER TABLE materials ADD COLUMN {col} {ddl}")
        except sqlite3.OperationalError:
            pass
    con.execute("CREATE INDEX IF NOT EXISTS idx_location ON materials(location)")
    # 写操作审计(对齐 2026 MCP 安全实践「谁在何时改了什么」,见最佳实践 §17.3):
    # 只记录显式变更(标签/描述/删除/打标/OCR),bridge 批量登记不记(幂等同步非人为变更)。
    con.execute(
        """CREATE TABLE IF NOT EXISTS history(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ts TEXT,
            actor TEXT,
            action TEXT,
            target_id TEXT,
            detail TEXT
        )"""
    )
    # 收藏(与素材本体解耦的置顶标记;索引重建/扫描不丢,零迁移风险)
    con.execute(
        """CREATE TABLE IF NOT EXISTS favorites(
            mid TEXT PRIMARY KEY,
            created_at TEXT
        )"""
    )
    # 素材版本(维度 J):每次可编辑元数据变更前存一份**写前整行快照**,可精确回滚。
    # 与 history 的区别:history 只记「谁在何时改了什么」的自由文本审计(不可回滚),
    # versions 存结构化 old 值(payload JSON),是真正的版本追踪+回滚能力。
    con.execute(
        """CREATE TABLE IF NOT EXISTS versions(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            mid TEXT,
            ts TEXT,
            actor TEXT,
            action TEXT,
            payload TEXT,
            note TEXT
        )"""
    )
    con.execute("CREATE INDEX IF NOT EXISTS idx_versions_mid ON versions(mid, id)")
    con.commit()
    con.close()


# ---------- 写操作审计 ----------
def log_history(actor, action, target_id="", detail=""):
    """记录一条写操作审计。任何失败都不抛错(审计不该阻塞业务)。"""
    try:
        con = _con()
        con.execute(
            "INSERT INTO history(ts,actor,action,target_id,detail) VALUES(?,?,?,?,?)",
            (time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
             actor or "app", action, target_id or "", (detail or "")[:300]),
        )
        con.commit()
        con.close()
    except Exception:
        pass


def get_history(limit=50, target_id=""):
    """按时间倒序返回写操作审计记录(可选按素材过滤)。"""
    con = _con()
    con.row_factory = sqlite3.Row
    if target_id:
        rows = con.execute(
            "SELECT * FROM history WHERE target_id=? ORDER BY id DESC LIMIT ?",
            (target_id, int(limit)),
        ).fetchall()
    else:
        rows = con.execute(
            "SELECT * FROM history ORDER BY id DESC LIMIT ?", (int(limit),)
        ).fetchall()
    con.close()
    return [dict(r) for r in rows]


# ---------- 素材版本管理(维度 J:结构化快照 + 可回滚) ----------
# 只版本化「用户可编辑的元数据」。文件本体 / 派生路径 / 索引位置不属于版本:
# 它们由 ingest/扫描/索引重定向改写,回滚会把 rel_path 指到已不存在的文件。
VERSION_FIELDS = ("name", "orig_name", "tags", "ai_tags", "description",
                  "form", "topics", "usage", "source", "kind", "ext", "rel_path")


def _versioned_update(mid, fields, actor="app", action="update",
                      log_action=None, detail=None):
    """元数据写入的唯一咽喉:**同一连接/事务**内完成 写前快照 → UPDATE → 审计。

    * payload 存**写前**的 VERSION_FIELDS 整行快照(结构化,可精确回滚);
    * 只有 VERSION_FIELDS 里的字段真发生变化才建版本,避免派生动作用海量空版本灌库;
    * `log_action` 由显式写入口传入,才会顺带写 history(避免 autotag/describe 等
      自己已 log_history 的调用方重复记审计);
    * 值无变化直接 rollback 返回,不产生版本也不产生审计。
    返回 {ok, changed, version_id, diff}。
    """
    if not fields:
        return {"ok": False, "changed": False, "version_id": None,
                "diff": {}, "error": "no fields"}
    con = _con()
    con.row_factory = sqlite3.Row
    try:
        row = con.execute("SELECT * FROM materials WHERE id=?", (mid,)).fetchone()
        if not row:
            con.rollback()
            return {"ok": False, "changed": False, "version_id": None,
                    "diff": {}, "error": "not found: " + str(mid)}
        cur = dict(row)
        diff = {k: {"old": cur.get(k), "new": v}
                for k, v in fields.items() if cur.get(k) != v}
        if not diff:
            con.rollback()
            return {"ok": True, "changed": False, "version_id": None, "diff": {}}
        vid = None
        if any(k in VERSION_FIELDS for k in diff):
            payload = {k: cur.get(k, "") for k in VERSION_FIELDS}
            ts = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            con.execute(
                "INSERT INTO versions(mid,ts,actor,action,payload,note) VALUES(?,?,?,?,?,?)",
                (mid, ts, actor or "app", action,
                 json.dumps(payload, ensure_ascii=False), (detail or "")[:300]))
            vid = con.execute("SELECT last_insert_rowid()").fetchone()[0]
        cols = ", ".join(f"{k}=?" for k in fields)
        con.execute(f"UPDATE materials SET {cols} WHERE id=?",
                    list(fields.values()) + [mid])
        if log_action:
            d = detail or "; ".join(
                f"{k}: {v['old']!r} -> {v['new']!r}" for k, v in diff.items())
            con.execute(
                "INSERT INTO history(ts,actor,action,target_id,detail) VALUES(?,?,?,?,?)",
                (time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                 actor or "app", log_action, mid, (d or "")[:300]))
        con.commit()
        return {"ok": True, "changed": True, "version_id": vid, "diff": diff}
    except Exception as e:
        con.rollback()
        return {"ok": False, "changed": False, "version_id": None,
                "diff": {}, "error": "%s: %s" % (type(e).__name__, e)}
    finally:
        con.close()


def list_versions(mid=None, limit=50):
    """按时间倒序列出版本(不含完整 payload,只给摘要)。"""
    con = _con()
    con.row_factory = sqlite3.Row
    if mid:
        rows = con.execute(
            "SELECT id,mid,ts,actor,action,note FROM versions WHERE mid=? "
            "ORDER BY id DESC LIMIT ?", (mid, int(limit))).fetchall()
    else:
        rows = con.execute(
            "SELECT id,mid,ts,actor,action,note FROM versions "
            "ORDER BY id DESC LIMIT ?", (int(limit),)).fetchall()
    con.close()
    return [dict(r) for r in rows]


def get_version(version_id):
    """返回单条版本详情(payload 解析为 dict);不存在返回 None。"""
    con = _con()
    con.row_factory = sqlite3.Row
    r = con.execute("SELECT * FROM versions WHERE id=?", (int(version_id),)).fetchone()
    con.close()
    if not r:
        return None
    v = dict(r)
    try:
        v["payload"] = json.loads(v.get("payload") or "{}")
    except Exception:
        v["payload"] = {}
    return v


def version_diff(version_id):
    """版本快照 vs 当前状态:返回 {字段: {version, current}}(只列有差异的)。"""
    v = get_version(version_id)
    if not v:
        return None
    cur = get_material(v["mid"]) or {}
    return {k: {"version": old, "current": cur.get(k)}
            for k, old in v["payload"].items() if cur.get(k) != old}


def restore_version(version_id, actor="app", dry_run=True):
    """回滚到某版本的写前快照。

    默认 **dry_run=True**(护栏):只返回 diff 不写库;调用方(CLI `--apply` /
    MCP `confirm=true`)显式关掉才真正执行。真正执行时 `_versioned_update` 会先把
    「回滚前状态」再存成一个新版本,因此回滚本身也可再回滚,历史永不丢失。
    """
    v = get_version(version_id)
    if not v:
        return {"ok": False, "error": "version not found: %s" % version_id}
    mid = v["mid"]
    cur = get_material(mid)
    if not cur:
        return {"ok": False, "error": "material not found: %s" % mid}
    fields = {k: old for k, old in v["payload"].items()
              if k in VERSION_FIELDS and cur.get(k) != old}
    preview = {"ok": True, "mid": mid, "version_id": int(version_id),
               "fields": {k: {"current": cur.get(k), "restore": val}
                          for k, val in fields.items()}}
    if dry_run:
        return dict(preview, dry_run=True, changed=bool(fields))
    if not fields:
        return dict(preview, dry_run=False, changed=False, version_id=None)
    r = _versioned_update(
        mid, fields, actor=actor, action="before_restore",
        log_action="restore_version",
        detail=f"restore version {version_id} (pre-restore state snapshotted)")
    return {"ok": r["ok"], "dry_run": False, "changed": r["changed"],
            "mid": mid, "version_id": r["version_id"],
            "fields": preview["fields"], "error": r.get("error")}


def version_stats():
    """版本追踪概况:总版本数 / 覆盖素材数 / 最近一条(供维度 J 机制验证)。"""
    con = _con()
    con.row_factory = sqlite3.Row
    n = con.execute("SELECT COUNT(*) c FROM versions").fetchone()["c"]
    m = con.execute("SELECT COUNT(DISTINCT mid) c FROM versions").fetchone()["c"]
    con.close()
    return {"versions": n, "materials_with_versions": m,
            "version_fields": list(VERSION_FIELDS)}


def prune_versions(mid, keep=50, dry_run=True):
    """治理:某素材只保留最近 keep 条版本(默认 dry-run,--apply 才删)。"""
    con = _con()
    con.row_factory = sqlite3.Row
    rows = con.execute("SELECT id FROM versions WHERE mid=? ORDER BY id DESC",
                       (mid,)).fetchall()
    doomed = [r["id"] for r in rows[int(keep):]]
    if not dry_run and doomed:
        con.executemany("DELETE FROM versions WHERE id=?", [(i,) for i in doomed])
        con.commit()
    con.close()
    return {"ok": True, "mid": mid, "kept": min(len(rows), int(keep)),
            "would_delete": len(doomed), "deleted": 0 if dry_run else len(doomed),
            "dry_run": bool(dry_run)}


def add_material(**kw):
    # form/topics/usage 为新增结构化分类列,默认空串——旧调用方(不带这三参数的 ingest/
    # bridge/测试助手)必须继续可用,否则 INSERT 绑定参数缺失直接抛 ProgrammingError。
    kw.setdefault("form", "")
    kw.setdefault("topics", "")
    kw.setdefault("usage", "")
    con = _con()
    con.execute(
        """INSERT OR REPLACE INTO materials
           (id,kind,ext,name,rel_path,size,sha256,tags,description,source,orig_name,created_at,
            form,topics,usage)
           VALUES(:id,:kind,:ext,:name,:rel_path,:size,:sha256,:tags,:description,:source,:orig_name,:created_at,
            :form,:topics,:usage)""",
        kw,
    )
    con.commit()
    con.close()
    bump_generation()             # 所有新增入库的统一咽喉(ingest/scan/bridge/测试)


def get_material(mid):
    con = _con()
    con.row_factory = sqlite3.Row
    r = con.execute("SELECT * FROM materials WHERE id=?", (mid,)).fetchone()
    con.close()
    return dict(r) if r else None


def _update_material(mid, **fields):
    """就地更新素材字段(描述/标签等),按 id 定位。

    2026-11-10 起统一走 `_versioned_update` 这个咽喉:可编辑元数据的变更会在同一
    事务里自动留下**写前快照**(维度 J 版本追踪);派生字段(location/external_path/
    size…)仍只是普通 UPDATE,不产生版本。所有既有调用方无需改动。
    """
    if not fields:
        return
    _versioned_update(mid, fields, actor="app", action="update")
    bump_generation()             # 标签/描述/分类变更影响检索与统计,缓存立即失效


def all_materials():
    con = _con()
    con.row_factory = sqlite3.Row
    rows = con.execute("SELECT * FROM materials ORDER BY created_at DESC").fetchall()
    con.close()
    return [dict(r) for r in rows]


def _tokens(s):
    """零依赖分词:英文/数字按词,中文按单字+bigram。返回 token 集合。"""
    s = (s or "").lower()
    toks = set()
    for m in re.findall(r"[a-z0-9]+", s):
        toks.add(m)
    cn = re.findall(r"[一-鿿]", s)
    for w in cn:
        toks.add("c:" + w)
    for i in range(len(cn) - 1):
        toks.add("b:" + cn[i] + cn[i + 1])
    return toks


# 字段权重:名称最重,其次标签,再次描述,路径最轻。
_FIELD_WEIGHT = {"name": 3.0, "tags": 2.5, "description": 1.5, "rel_path": 1.0}


def _path_tokens(p):
    """路径分词,只取末 3 段。

    必要性(实测):外部引用的 rel_path 是**绝对路径**,里面含工作区/项目名
    (如 `…\\Vitual\\subtitle_pipeline\\…`),于是查"字幕/subtitle"时 **341 条全部命中**,
    命中数直接失去意义。末 3 段保留了阶段目录(media/dehardsub/deblur/mosaic)与 job id,
    去掉的是工作区前缀。"""
    parts = [x for x in re.split(r"[\\/]+", p or "") if x and x != ":"]
    return _tokens(" ".join(parts[-3:]))


def _tok_w(t):
    """token 类型权重:英文/数字意图词全权;中文 bigram 噪声大降权;中文单字最弱。
    必要性:本库元数据是英文,中文问句真正起作用的是同义词表扩出的英文词;
    而中文描述(如 bilibili 视频标题)与查询中文 bigram 任意重叠会造成大量误召回、
    把真正命中的英文素材挤下前排。降权中文后,英文意图词重新主导排序。

    单字权重 0.3→0.1(2026-10-08):实测查「印章」时,`字幕_印地文_hi.srt` 仅凭
    name 里一个「印」字在 3.0 权重通道拿 0.9 分,压过 visual sidecar 里真含
    「印章」的素材(0.35 通道)。单字重叠是词素级巧合而非词级命中,必须压到
    即使乘 name 的 3.0 也低于 sidecar 的精确 bigram(3.0*0.1=0.3 < 0.35*1.0=0.35)。"""
    if t[:2] == "b:":
        return 0.5
    if t[:2] == "c:":
        return 0.1
    return 1.0


def _sc_tok_w(t):
    """sidecar 自由文本(OCR/画面描述)通道的 token 权重,与 _tok_w 刻意不同:
    * 中文 bigram 给全权 1.0——sidecar 是中文自由文本,bigram 在这里就是「词」,
      精确命中是强信号(查「印章」命中描述里的「印章」标签);
    * 中文单字直接剔除(返回 0)——大段字幕/描述里出现任意单字太常见,
      「排骨」的 31 条 0.105 平分噪声全部来自单字重叠,是纯噪声源。
    """
    if t[:2] == "c:":
        return 0.0
    return 1.0


# 画面 OCR 文本的词法权重:刻意远低于 name(3.0)/tags(2.5)/description(1.5)。
# OCR 是自由字幕文本,内含 bilibili/字幕 等高频泛词;若与 description 同权参与会稀释
# 基于精确 token 的排序(实测 240 条批量 OCR 后 ndcg 0.84→0.80)。低权重既保留
# 稀有 OCR 字符串(如"茄猫的罐头")的精确命中,又不足以扰动常规查询排序。
_OCR_FIELD_WEIGHT = 0.35
_OCR_TEXT_CACHE = {}


def _ocr_text(mid):
    """读素材的画面 OCR sidecar 文本(index/ocr/<id>.txt),带进程内缓存。无则 ''。

    缓存按 sidecar 的 **(mtime, size)** 校验,而非只按 id:长驻进程(MCP server /
    --watch 守护)若在另一进程重跑 OCR(cli.py ocr 写新 sidecar)后继续工作,只按 id
    命中会永远返回旧文本(无 TTL、无容量上限的纯 id 缓存是真实陈旧风险)。"""
    sc = ocr_sidecar_path(mid or "")
    st = None
    if sc:
        try:
            st = (os.path.getmtime(sc), os.path.getsize(sc))
        except OSError:
            st = None
    cached = _OCR_TEXT_CACHE.get(mid)
    if cached is not None and cached[0] == st:
        return cached[1]
    t = ""
    if sc and os.path.isfile(sc):
        try:
            with open(sc, "r", encoding="utf-8", errors="ignore") as f:
                t = f.read().strip()
        except Exception:
            pass
    _OCR_TEXT_CACHE[mid] = (st, t)
    return t


# 画面描述(VLM 生成)文本的词法权重:与 OCR 同构,刻意远低于 name(3.0)/tags(2.5)/
# description(1.5)。画面描述是自由文本(物体/场景/动作),若与 description 同权参与会稀释
# 基于精确 token 的排序。低权重既保留稀有画面词(如"排骨""红烧肉")的精确命中,
# 又不足以扰动常规查询排序。
_VISUAL_FIELD_WEIGHT = 0.35
_ASR_FIELD_WEIGHT = 0.35
_VISUAL_TEXT_CACHE = {}
_ASR_TEXT_CACHE = {}


def _visual_text(mid):
    """读素材的画面描述 sidecar 文本(index/visual/<id>.txt),带进程内缓存。无则 ''。

    与 `_ocr_text` 同构:缓存按 sidecar 的 (mtime, size) 校验,长驻进程(MCP server /
    --watch 守护)若在另一进程重跑 visual(cli.py visual 写新 sidecar)后继续工作,只按 id
    命中会永远返回旧文本。"""
    sc = visual_sidecar_path(mid or "")
    st = None
    if sc:
        try:
            st = (os.path.getmtime(sc), os.path.getsize(sc))
        except OSError:
            st = None
    cached = _VISUAL_TEXT_CACHE.get(mid)
    if cached is not None and cached[0] == st:
        return cached[1]
    t = ""
    if sc and os.path.isfile(sc):
        try:
            with open(sc, "r", encoding="utf-8", errors="ignore") as f:
                t = f.read().strip()
        except Exception:
            pass
    _VISUAL_TEXT_CACHE[mid] = (st, t)
    return t


def _asr_text(mid):
    """读视频/音轨的转写 sidecar(index/asr/<id>.txt)。无则 ''。按 mtime 校验缓存。"""
    sc = asr_sidecar_path(mid or "")
    st = None
    if sc:
        try:
            st = (os.path.getmtime(sc), os.path.getsize(sc))
        except OSError:
            st = None
    cached = _ASR_TEXT_CACHE.get(mid)
    if cached is not None and cached[0] == st:
        return cached[1]
    t = ""
    if sc and os.path.isfile(sc):
        try:
            with open(sc, "r", encoding="utf-8", errors="ignore") as f:
                t = f.read().strip()
        except Exception:
            pass
    _ASR_TEXT_CACHE[mid] = (st, t)
    return t


# 受控词表自动标签(SigLIP2 zero-shot + VLM 互验)文本的词法权重:与 OCR/visual 同构。
# 标签出自人工维护词表(tag_vocab.py),比自由文本可信,但仍低于 name/tags——
# 一帧可以同时"像"很多标签,阈值过滤后仍可能混入近邻词(如查鸡腿出鸡翅)。
_AUTOTAG_FIELD_WEIGHT = 0.35
_AUTOTAG_TEXT_CACHE = {}


def autotag_sidecar_path(mid):
    """素材的自动标签 sidecar 路径(index/autotags/<id>.json;派生数据,可随时重建)。"""
    mid = str(mid or "").strip()
    if not mid or any(c in mid for c in "\\/.:"):
        return None                              # 防路径拼接注入(同 ocr_sidecar_path)
    return os.path.join(AUTOTAG_DIR, mid + ".json")


def _autotags_text(mid):
    """读自动标签 sidecar 并压平成可检索文本(每标签「中文 英文」一行),带进程内缓存。
    无 sidecar 返回 ''。缓存按 (mtime,size) 校验,与 _ocr_text 同构。"""
    sc = autotag_sidecar_path(mid or "")
    st = None
    if sc:
        try:
            st = (os.path.getmtime(sc), os.path.getsize(sc))
        except OSError:
            st = None
    cached = _AUTOTAG_TEXT_CACHE.get(mid)
    if cached is not None and cached[0] == st:
        return cached[1]
    t = ""
    if sc and os.path.isfile(sc):
        try:
            with open(sc, "r", encoding="utf-8") as f:
                data = json.load(f)
            lines = []
            for key in ("verified", "auto", "open"):
                for tg in data.get(key) or []:
                    zh, en = (tg.get("zh") or "").strip(), (tg.get("en") or "").strip()
                    if zh or en:
                        lines.append(" ".join(x for x in (zh, en) if x))
            t = "\n".join(lines)
        except Exception:
            t = ""
    _AUTOTAG_TEXT_CACHE[mid] = (st, t)
    return t


def _score_sidecar_channel(q_tokens, text, q_bigram_count):
    """画面/OCR/转写侧通道打分(步骤 11 噪声收紧)。

    仅在中文 bigram 重叠达到阈值时计分。query 有多个 bigram 时要求 ≥2 个 bigram 重叠,
    避免单一 bigram 与大量画面描述/字幕碰撞(汉字 bigram 噪声把无关素材拉进前排);
    单 bigram 短查询(如「台词」)仍正常计分,不误伤。拉丁词权重保持 1,不被汉字规则误伤。"""
    toks = _tokens(text)
    if not toks:
        return 0.0
    ov = q_tokens & toks
    ov = {t for t in ov if _sc_tok_w(t) > 0}
    if not ov:
        return 0.0
    bigrams = [t for t in ov if t.startswith("b:")]
    if q_bigram_count >= 2 and len(bigrams) < 2:
        return 0.0
    return sum(_sc_tok_w(t) for t in ov)


def _score(q_tokens, m):
    """加权近似打分:query token 与素材各字段 token 重叠累计(按类型加权,见 _tok_w)。

    含一层**松匹配**:英文/数字 token 长度 ≥5 时,互为子串也算命中(权重 0.6)。
    实测必要性:数据里是 `demosaic`,查 `mosaic` 时严格分词匹配不上;
    `dehardsub` 同理。松匹配只在严格匹配为 0 时才尝试,避免误召回放大。"""
    sc = 0.0
    for field, w in _FIELD_WEIGHT.items():
        dt = _path_tokens(m.get(field, "")) if field == "rel_path" else _tokens(m.get(field, ""))
        ov = q_tokens & dt
        if ov:
            sc += w * sum(_tok_w(t) for t in ov)
            continue
        loose = 0.0
        for qt in q_tokens:
            if len(qt) < 5 or qt[:2] in ("c:", "b:"):
                continue
            if any(qt in d for d in dt):
                loose += _tok_w(qt) * 0.6
        if loose:
            sc += w * loose
    # 画面 OCR 文本:独立低权重通道(见 _OCR_FIELD_WEIGHT)。
    # 权重走 _sc_tok_w:bigram 全权、单字剔除(sidecar 大段自由文本里单字重叠是纯噪声)
    q_bigram = sum(1 for t in q_tokens if t.startswith("b:"))
    # 每个 sidecar 只读一次到局部变量:原先 _tokens() 与 _score_sidecar_channel()
    # 各读一遍文件,大批量检索时重复 I/O 翻倍。
    ocr_text = _ocr_text(m.get("id", ""))
    ot = _tokens(ocr_text)
    if ot:
        s = _score_sidecar_channel(q_tokens, ocr_text, q_bigram)
        if s:
            sc += _OCR_FIELD_WEIGHT * s
    # 画面描述(VLM 生成):独立低权重通道(见 _VISUAL_FIELD_WEIGHT),与 OCR 同构
    visual_text = _visual_text(m.get("id", ""))
    vt = _tokens(visual_text)
    if vt:
        s = _score_sidecar_channel(q_tokens, visual_text, q_bigram)
        if s:
            sc += _VISUAL_FIELD_WEIGHT * s
    # 转写(同 job 字幕挂到视频/音轨):与 OCR 同权重。不写 description。
    asr_text = _asr_text(m.get("id", ""))
    at = _tokens(asr_text)
    if at:
        s = _score_sidecar_channel(q_tokens, asr_text, q_bigram)
        if s:
            sc += _ASR_FIELD_WEIGHT * s
    # 受控词表自动标签(SigLIP2 zero-shot):独立低权重通道,与 OCR/visual 同构。
    autotags_text = _autotags_text(m.get("id", ""))
    gt = _tokens(autotags_text)
    if gt:
        s = _score_sidecar_channel(q_tokens, autotags_text, q_bigram)
        if s:
            sc += _AUTOTAG_FIELD_WEIGHT * s
    return sc


def query_materials(q="", kind="", tag=""):
    """按筛选条件取出并排好序的全部结果(不分页)。
    q 为空时按时间倒序(等同浏览全部);有 q 时按加权得分倒序。"""
    con = _con()
    con.row_factory = sqlite3.Row
    sql = "SELECT * FROM materials WHERE 1=1"
    params = []
    if kind:
        sql += " AND kind=?"
        params.append(kind)
    if tag:
        sql += " AND tags LIKE ?"
        params.append(f"%{tag}%")
    rows = con.execute(sql, params).fetchall()
    con.close()
    rows = [dict(r) for r in rows]

    if not q:
        rows.sort(key=lambda m: m["created_at"], reverse=True)
        return rows

    qt = _tokens(q)
    if not qt:
        return rows

    scored = [(_score(qt, m), m) for m in rows]
    scored = [(s, m) for s, m in scored if s > 0]
    # 平分确定性 tie-break:同分按创建时间倒序,避免 SQL 无序导致的
    # 「同分结果每次刷新顺序乱跳」(实测查「印章」27 条 0.385 平分)。
    scored.sort(key=lambda x: (x[0], x[1].get("created_at") or ""), reverse=True)
    return [m for _, m in scored]


# 排序结果缓存(2025 混合检索最佳实践:候选召回+排序是整条链最贵的一步,
# 且 /api/count 与各页 /api/list 用的是**同一组** q/kind/tag/mode)。
# 缓存在 _ranked 层共享,让「取总数」和「翻每一页」只算一次 ranking(尤其语义模式
# 要同步调 ollama embedding)。TTL + HUB_GENERATION 双重失效,写操作后立即重算。
_RANK_CACHE = {}
_RANK_LOCK = threading.Lock()
_RANK_COMPUTING = {}            # _rk -> Event:同一查询在算时,其余请求在此等待(防惊群)
_RANK_TTL = float(os.environ.get("VITUAL_RANK_TTL", "30"))


def _ranked(q="", kind="", tag="", mode="auto"):
    """统一检索入口:返回 (结果列表, 是否用了语义)。带共享结果缓存。

    并发安全:只按「同一查询键」互斥,不同查询并行计算 —— 否则一条慢语义查询
    (ollama 模型加载可达分钟级)会卡住全局锁,导致所有 /api/list、/api/count 排队超时。
    """
    # 归一化:count_materials 传原始 q、search 已译过 q,统一后命中同一缓存键。
    _cq = _maybe_translate(q or "")
    _rk = (_cq, kind, tag, mode)
    _now = time.time()
    _c = _RANK_CACHE.get(_rk)
    if _c and _now - _c[0] < _RANK_TTL and _c[1] == HUB_GENERATION:
        return [dict(m) for m in _c[2]], _c[3]   # 返回副本,避免调用方污染缓存
    # 仅对「同一查询」加锁:持有者计算,其余同键请求等待其结果(防惊群重复排序)
    with _RANK_LOCK:
        ev = _RANK_COMPUTING.get(_rk)
        if ev is None:
            ev = _RANK_COMPUTING[_rk] = threading.Event()
            _i_am_computer = True
        else:
            _i_am_computer = False
    if _i_am_computer:
        try:
            rows, used = _ranked_uncached(_cq, kind, tag, mode)
            with _RANK_LOCK:
                if len(_RANK_CACHE) >= 128:         # 有界,避免大库下无上限增长
                    _RANK_CACHE.clear()
                _RANK_CACHE[_rk] = (time.time(), HUB_GENERATION, rows, used)
        finally:
            with _RANK_LOCK:
                _RANK_COMPUTING.pop(_rk, None)
            ev.set()                            # 即使异常也放行等待者(且此时缓存已写入)
        return [dict(m) for m in rows], used
    else:
        ev.wait()                              # 等持有者算完
        _c = _RANK_CACHE.get(_rk)
        if _c and _c[1] == HUB_GENERATION:
            return [dict(m) for m in _c[2]], _c[3]
        # 极少:等待后仍无缓存(被清/代际变)→ 退化为自行计算(不加锁,避免死锁)
        rows, used = _ranked_uncached(_cq, kind, tag, mode)
        return [dict(m) for m in rows], used


def _ranked_uncached(q="", kind="", tag="", mode="auto"):
    """实际排序逻辑(无缓存)。没有 q 时就是 kind/tag 过滤 + 时间倒序。"""
    if not q:
        return query_materials("", kind, tag), False
    q2 = expand_query(q)                 # 中文问句补上语料英文词汇
    lex = query_materials(q2, kind, tag)
    if mode == "lexical":
        return lex, False
    if not embed_probe()["ok"]:
        rows = _append_body_hits(q2, lex, kind, tag)
        return _append_clip_hits(q2, rows, kind), False
    # 语义检索在「kind/tag 过滤后的整个语料」上排名,才能召回词法完全没命中的条目
    base = query_materials("", kind, tag)
    rows, used = semantic_rank(q2, base, lex)
    # 字幕/文档正文只追加在已有排序之后,不改词法名次(门禁看的是 lexical 路径)。
    rows = _append_body_hits(q2, rows, kind, tag)
    rows = _append_clip_hits(q2, rows, kind)
    return rows, used


_RAW_BODY_NAME_RE = re.compile(r"(_raw|_progress|_meta|_debug)\.(json|jsonl|txt|log)$",
                               re.IGNORECASE)


def _append_body_hits(q, rows, kind, tag):
    """文档和字幕的正文在 chunk_search 里,面板主检索原先只看描述。
    命中且不在当前结果里的,附在末尾。画面类不走这里(正文通道会把 OCR 噪声带进来)。
    流水线 run 产物(_raw/_progress/_meta/_debug 日志)不进正文通道:它们只是
    撞词的原始记录(实测查「鸡腿」时 multipass_raw.json 凭转写 payload 混入),
    仍可按名称/标签搜到。"""
    if kind and kind != "docs":
        return rows
    try:
        extra = chunk_search(q, limit=20, kind=kind or "", tag=tag or "")
    except Exception:
        return rows
    have = {m.get("id") for m in rows}
    add = [m for m in extra
           if m.get("id") not in have
           and m.get("kind") == "docs"
           and not _RAW_BODY_NAME_RE.search(m.get("name") or "")]
    return rows + add if add else rows


def _query_intent(q):
    """文件名、编号、type:/job: 走精确检索;问台词不拿画面向量补。"""
    s = (q or "").strip()
    low = s.lower()
    if low.startswith(("type:", "job:", "tag:", "id:")) or "\\" in s or "/" in s:
        return "id"
    if re.fullmatch(r"[0-9a-f]{8,}", low):
        return "id"
    if any(k in s for k in ("台词", "字幕", "说了", "听到", "这句话")):
        return "speech"
    return "text"


# ── 决策模型（SystemOne）可选兜底 ─────────────────────────────────
# 实测单次约 1.7s（Clef-Flash 权重 6.49GB 超出 6GB 显存只能部分 offload），
# 因此默认关闭：只用于离线/批量实验，绝不进交互式同步链路（见决策模型文档 §7）。

_DECISION_CRITERIA = {
    "id": "查询是找某个具体文件/素材编号/ID，或带 type: job: tag: id: 前缀，或形如路径/文件名",
    "speech": "查询是在找台词/字幕内容，例如问某句话、某段对白、视频里说了什么",
    "text": "查询是普通内容检索，找某类素材（如某道菜、某个场景、某个人物）",
    # 无原生弃权机制：必须保留“其他”，否则模糊/无关查询会被强行归入前三类（验证实证）。
    "other": "查询不属于上述任何一类（闲聊/无关/无法归类/非素材检索请求）",
}


# 业务意图（第二套 criteria）：面向 agent/离线链路的操作类型分类，与检索意图分开，
# 互不污染。默认不被检索热路径使用；仅 agent 预评估等离线场景显式传入。
_DECISION_BIZ_CRITERIA = {
    "query": "查询/检索素材或数据（只读操作）",
    "ingest": "入库/新增/处理媒体素材（写操作）",
    "update": "更新标签/描述/打标（写操作，低风险）",
    "delete": "删除素材/清空/覆盖（写操作，高风险）",
    # 无原生弃权：保留 other 吸收无法归类请求。
    "other": "不属于上述任何一类（闲聊/无法归类）",
}


def decision_endpoint():
    """决策服务地址；env VITUAL_DECISION_URL > decision.conf > 空(关)。

    委托 decision_client 单一路径解析（env 优先、decision.conf KEY=VALUE 回退，可热切换）。
    """
    from decision_client import _endpoint
    return _endpoint()


def decision_call(body, timeout=None, retries=None):
    """统一调决策服务：本地 llama-server(/v1/systemone) 或 OpenRouter Decisions API。

    实现已抽到零依赖的 decision_client.decision_call（core / kb / mcp 共用,消除
    重复 HTTP 实现），统一：URL 识别、20s 超时兜底、4xx 不重试、5xx/超时指数退避、
    可选埋点。此处仅做埋点适配,保持本函数签名与既有调用方/单测不变。
    """
    from decision_client import decision_call as _dc

    def _rec(is_or, dur, ok, err):
        _record_decision(is_or, dur, ok, err)

    return _dc(body, timeout=timeout, retries=retries, recorder=_rec)


_DECISION_STATS = {"calls": 0, "ok": 0, "err": 0, "other": 0,
                   "dur_ms_sum": 0.0, "dur_ms_max": 0.0}


def decision_stats():
    """决策调用聚合快照(成功率/平均延迟/兜底率)，供监控。仅内存累计，不落盘。"""
    s = dict(_DECISION_STATS)
    calls = s.get("calls", 0)
    s["avg_ms"] = round(s["dur_ms_sum"] / calls, 1) if calls else 0.0
    s["ok_rate"] = round(s["ok"] / calls, 3) if calls else None
    s["other_rate"] = round(s["other"] / calls, 3) if calls else None
    s.pop("dur_ms_sum", None)
    return s


def _decision_stats_reset():
    """清空聚合计数（测试/运维用）。"""
    _DECISION_STATS.update(calls=0, ok=0, err=0, other=0,
                           dur_ms_sum=0.0, dur_ms_max=0.0)


def _record_decision(is_or, dur, ok, err):
    """决策调用可观测埋点(失败不冒泡,绝不影响主链路降级)+ 内存聚合。"""
    try:
        _DECISION_STATS["calls"] += 1
        _DECISION_STATS["ok" if ok else "err"] += 1
        ms = dur * 1000.0
        _DECISION_STATS["dur_ms_sum"] += ms
        _DECISION_STATS["dur_ms_max"] = max(_DECISION_STATS["dur_ms_max"], ms)
    except Exception:
        pass
    try:
        obs.record("decision", duration_ms=dur * 1000.0, ok=ok,
                   backend="openrouter" if is_or else "local",
                   err=(err or "")[:120])
    except Exception:
        pass


def decision_choice_intent(q, criteria=None):
    """调 /v1/systemone 的 choice 原语判意图，返回 (intent, prob, conf) 或 None。

    criteria=None 默认检索意图(_DECISION_CRITERIA)；传 _DECISION_BIZ_CRITERIA 走业务
    意图分类(两套 criteria 分开,互不污染)。返回 None 统一语义为「放弃兜底、回落规则
    默认 text」：服务关/失败、模型归入 other、或 choice 不合法。因无原生弃权机制,
    criteria 已含 other 选项,模糊/无关查询应被它吸收而非强行归类(验证实证)。
    """
    base = decision_endpoint()
    if not base or not (q or "").strip():
        return None
    crit = criteria or _DECISION_CRITERIA
    body = {
        "state": "用户查询：%s" % q.strip(),
        "questions": {
            "intent": {
                "type": "choice",
                "instructions": "这条查询属于哪类意图？若都不匹配选 other。",
                "criteria": crit,
            }
        },
    }
    ans = decision_call(body)
    if not ans:
        return None
    a = ans.get("intent", {})
    choice = a.get("choice")
    if not choice or choice == "other" or choice not in crit:
        # 预期兜底(非失败)：模糊/无关查询被 Jev 收进 other,与 4xx/超时失败区分,
        # 单独埋点便于监控兜底率。
        try:
            _DECISION_STATS["other"] += 1
            obs.record("decision_intent_other", query=(q or "")[:60])
        except Exception:
            pass
        return None
    probs = a.get("probabilities") or {}
    return choice, float(probs.get(choice, 0.0)), float(a.get("confidence", 0.0))


def _query_intent_decided(q, min_conf=None):
    """规则优先 + 决策模型兜底。

    规则命中 id/speech 直接返回（零延迟、可解释）；仅当规则兜底为 text
    且决策服务显式开启时才问模型；低置信或服务不可用一律回落 text。

    中文兜底：决策模型 CJK 准确率低于英文(官方 jaggedness 已知),故含中文时
    提高门槛到 0.7(除非显式配置更低),低置信直接回落规则默认 text。
    """
    base = _query_intent(q)
    if base != "text" or not decision_endpoint():
        return base
    if min_conf is None:
        try:
            min_conf = float(os.environ.get("VITUAL_DECISION_MIN_CONF", "0.6"))
        except ValueError:
            min_conf = 0.6
    if _has_cjk(q) and min_conf < 0.7:
        min_conf = 0.7
    got = decision_choice_intent(q)
    if got and got[1] >= min_conf and got[2] >= min_conf:
        return got[0]
    return "text"


_CJK_RE = re.compile(r"[\u3400-\u9fff\uf900-\ufaff\u3040-\u30ff\uac00-\ud7af]")
def _has_cjk(s):
    """粗判是否含中日韩字符(用于中文场景的保守降级)。"""
    return bool(_CJK_RE.search(s or ""))


def decision_noul(question, state, true_crit=None, false_crit=None):
    """调 /v1/systemone 的 noul 原语判断命题真假，返回 P(为真) 或 None（服务关/失败）。"""
    base = decision_endpoint()
    if not base or not (question or "").strip():
        return None
    body = {
        "state": "上下文：%s\n命题：%s" % (state, question),
        "questions": {
            "q": {
                "type": "noul",
                "instructions": question,
                "criteria": {
                    "true": true_crit or "命题成立",
                    "false": false_crit or "命题不成立",
                },
            }
        },
    }
    ans = decision_call(body)
    if not ans:
        return None
    a = ans.get("q", {})
    if "noul" not in a:
        return None
    return float(a["noul"])


def _arbiter_annotate(auto_items, scores, thr, high=None):
    """把批量 noul 分数映射到 auto 条目的 arbiter 字段（纯函数，便于单测）。

    三档语义（对齐置信门控）：>=high(默认0.9,VITUAL_DECISION_HIGH)=pass 强支撑；
    [thr,high)=partial 部分支撑；<thr 或 None(服务失败/无分数)=fail，不误放行。"""
    import os as _os
    if high is None:
        try:
            high = float(_os.environ.get("VITUAL_DECISION_HIGH", "0.9"))
        except ValueError:
            high = 0.9
    for i, item in enumerate(auto_items):
        p = scores.get("a%d" % i)
        if p is None:
            item["arbiter"] = "fail"
        elif p >= high:
            item["arbiter"] = "pass"
        elif p >= thr:
            item["arbiter"] = "partial"
        else:
            item["arbiter"] = "fail"
    return auto_items


def decision_batch_noul(questions, state, timeout=None):
    """一次请求批量仲裁多个 noul 命题（llama-server 单请求可答多题）。

    questions: {id: (instructions, true_crit, false_crit)} ；返回 {id: prob_or_None}。
    """
    base = decision_endpoint()
    if not base:
        return {}
    if timeout is None:
        try:
            timeout = float(os.environ.get("VITUAL_DECISION_TIMEOUT", "6"))
        except ValueError:
            timeout = 6.0
    q = {}
    for qid, (instr, tc, fc) in questions.items():
        q[qid] = {
            "type": "noul",
            "instructions": instr,
            "criteria": {"true": tc or "命题成立", "false": fc or "命题不成立"},
        }
    from decision_client import truncate_state as _trunc
    body = {"state": _trunc(state), "questions": q}
    ans = decision_call(body, timeout=timeout)
    if not ans:
        return {}
    return {qid: (float(a.get("noul")) if a.get("noul") is not None else None)
            for qid, a in ans.items()}


def decision_citation_supported(answer, sources):
    """P1-2 引用核查：回答是否被检索资料支撑。关/失败返回 None（=降级关闭）。

    统一走 decision_client（重试/20s 兜底/截断）；新增埋点。长上下文已截断防腐烂。
    返回 noul(0-1,越高越支撑)；是否降级由 citation_gate 决定。"""
    if not decision_endpoint():
        return None
    import os as _os
    from decision_client import truncate_state as _trunc
    try:
        max_src = int(_os.environ.get("VITUAL_DECISION_MAX_SRC", "5"))
    except ValueError:
        max_src = 5
    src = (sources or [])[:max_src]
    ctx = "\n".join(
        "[%d] %s（%s）：%s" % (i + 1, c.get("label", ""), c.get("source", ""), c.get("text", ""))
        for i, c in enumerate(src)
    )
    state = "回答：%s\n\n检索资料：\n%s" % (answer, ctx)
    state = _trunc(state)
    body = {"state": state, "questions": {
        "c": {"type": "noul", "instructions": "上述回答是否被检索资料支撑？",
              "criteria": {"true": "回答可由资料证实", "false": "回答含资料未支撑内容"}}}}
    ans = decision_call(body)
    if not ans:
        return None
    c = ans.get("c", {})
    noul = float(c["noul"]) if "noul" in c else None
    try:
        obs.record("decision_citation", ok=(noul is not None),
                   supported=noul, answer_len=len(answer or ""), max_src=max_src)
    except Exception:
        pass
    return noul


def citation_gate(answer, ctx):
    """P1-2 三档置信门控：整合判定 + 降级 + 详情（对齐 Jev 文档 System1/System2 分工）。

    返回 (answer, supported_or_None, detail_or_None)：
      detail=None          服务关闭/失败（不降级，原样返回）
      detail='strong'      supported >= VITUAL_DECISION_HIGH（默认0.9）强支撑，自动放行
      detail='partial'     [VITUAL_DECISION_MIN_CONF, HIGH) 部分支撑，放行但标注
      detail='unsupported' supported < MIN_CONF 降级为仅返回检索原文（前 N 条）
    """
    import os as _os
    supported = decision_citation_supported(answer, ctx)
    if supported is None:
        return answer, None, None
    try:
        thr = float(_os.environ.get("VITUAL_DECISION_MIN_CONF", "0.6"))
        high = float(_os.environ.get("VITUAL_DECISION_HIGH", "0.9"))
        max_src = int(_os.environ.get("VITUAL_DECISION_MAX_SRC", "5"))
    except ValueError:
        thr, high, max_src = 0.6, 0.9, 5
    if supported < thr:
        disp = ctx[:max_src]
        notice = "⚠️ 回答未被检索资料充分支撑，已降级为仅返回原始资料（前 %d 条）：\n\n" % max_src
        answer = notice + "\n\n".join(
            "[来源 %d] %s（%s）\n%s" % (i + 1, c["label"], c["source"], c["text"])
            for i, c in enumerate(disp)
        )
        return answer, supported, "unsupported"
    return answer, supported, ("strong" if supported >= high else "partial")


def _clip_text_floor():
    """以文搜图的命中分数线(模型自适应)。

    分数分布因模型而异,不能一把尺子量到底:
    * ViT-B-32/openai(旧):无关画面挤在 0.28 附近,相关 ≥0.32;
    * SigLIP2(2026-10-10 起):sigmoid 损失使余弦整体压低,实测无关 top≈0.089、
      相关 top≈0.127-0.146(翅鱼类)、半相关 0.10-0.12 → 分数线 0.11。
    可用 VITUAL_CLIP_TEXT_FLOOR 覆盖。"""
    env = os.environ.get("VITUAL_CLIP_TEXT_FLOOR", "").strip()
    if env:
        try:
            return float(env)
        except ValueError:
            pass
    model = (clip_probe().get("model") or "").lower()
    return 0.11 if "siglip2" in model else 0.32


def _hot_intent(q):
    """热路径意图:默认纯规则(零延迟);仅 VITUAL_DECISION_INTENT_HOT=1 才启用 Jev 兜底。

    检索热路径对延迟敏感,Jev 单次 1.7s+ 会拖慢交互,故默认纯规则;该开关仅供离线/
    实验性 A/B,开启后热路径也会引入决策延迟(不推荐线上开)。
    """
    if os.environ.get("VITUAL_DECISION_INTENT_HOT", "").strip().lower() in ("1", "true", "yes"):
        return _query_intent_decided(q)
    return _query_intent(q)


def _append_clip_hits(q, rows, kind):
    """以文搜图只在文字几乎没命中时补画面。

    实测无关画面的向量分彼此拉不开(ViT-B-32 挤在 0.28,SigLIP2 挤在 0.089 附近),
    平坦的一串高分不当命中,否则红印章会排到鸡翅前面。要顶部不低于模型自适应分数线
    (_clip_text_floor)且明显高于第二名。注意 SigLIP2 下多条同主题素材分数几乎相同
    (0.127/0.127/0.122),gap 阈值须相应放宽到 0.01,否则多命中会被误杀。
    """
    if _hot_intent(q) in ("id", "speech"):
        return rows
    if kind and kind not in ("images", "videos"):
        return rows
    if sum(1 for m in rows if _score(_tokens(q), m) > 0) >= 3:
        return rows
    floor = _clip_text_floor()
    try:
        found = search_by_text_image(q, limit=8, min_score=max(0.05, floor - 0.03))
    except Exception:
        return rows
    matches = found.get("matches") or []
    if len(matches) < 2:
        return rows
    top, second = matches[0]["score"], matches[1]["score"]
    if top < floor or (top - second) < 0.01:
        return rows
    have = {m.get("id") for m in rows}
    add = []
    for h in matches:
        if h["score"] < top - 0.01 or h["id"] in have:
            continue
        m = get_material(h["id"])
        if not m:
            continue
        m = dict(m)
        m["hit_via"] = "clip"
        add.append(m)
        have.add(h["id"])
    return rows + add if add else rows


def _clock_sec(stamp):
    """00:00:05,760 或 12.5s → 秒。解析失败返回 None。"""
    s = (stamp or "").strip().rstrip("s")
    if re.fullmatch(r"\d+(?:\.\d+)?", s):
        return float(s)
    m = re.match(r"(?:(\d+):)?(\d+):(\d+)[,.](\d+)", s)
    if not m:
        return None
    hh = int(m.group(1) or 0)
    return hh * 3600 + int(m.group(2)) * 60 + int(m.group(3)) + int(m.group(4)) / 1000.0


def _scene_bounds(mid, t):
    data = get_shots(mid) or {}
    for sc in data.get("scenes") or []:
        try:
            a, b = float(sc["start"]), float(sc["end"])
        except (KeyError, TypeError, ValueError):
            continue
        if a <= t <= b + 0.05:
            return a, b
    return None, None


def _mark_hit(q, m):
    """台词或带时间的画面描述命中时,标出秒数和所在镜头起点。"""
    qt = {t for t in _tokens(q) if _sc_tok_w(t) > 0}
    if not qt:
        return m
    for line in _asr_text(m.get("id", "")).splitlines():
        if not (_tokens(line) & qt):
            continue
        times = re.findall(r"\d{1,2}:\d{2}:\d{2}[,.]\d{1,3}", line)
        if not times:
            continue
        t = _clock_sec(times[0])
        if t is None:
            continue
        m["hit_via"] = "asr"
        m["hit_t"] = round(t, 3)
        a, b = _scene_bounds(m.get("id", ""), t)
        if a is not None:
            m["hit_shot"] = a
            m["hit_end"] = b
        return m
    for line in _visual_text(m.get("id", "")).splitlines():
        mm = re.match(r"\[(\d+(?:\.\d+)?)s\]", line.strip())
        if not mm or not (_tokens(line) & {t for t in qt if _sc_tok_w(t) > 0}):
            continue
        t = float(mm.group(1))
        m["hit_via"] = m.get("hit_via") or "visual"
        m["hit_t"] = round(t, 3)
        a, b = _scene_bounds(m.get("id", ""), t)
        if a is not None:
            m["hit_shot"] = a
            m["hit_end"] = b
        return m
    return m


_TRANSLATE_CACHE = {"model": None, "probed": False}

def _ollama_model_names():
    try:
        return [m["name"] for m in (_http_json(_embed_url() + "/api/tags", timeout=8).get("models") or [])]
    except Exception:
        return []

def _translate_model():
    """跨语检索桥接:选一个本地翻译模型(默认 translategemma:4b)。
    没有就返回 '',search 走原行为(零回归)。结果缓存避免每次检索都探 ollama。
    显式设了 VITUAL_TRANSLATE_MODEL 但该模型未装 → 返回 '' 不回退;
    仅当完全未设 env 才默认 translategemma(便于关闭做 A/B)。"""
    if _TRANSLATE_CACHE["probed"]:
        return _TRANSLATE_CACHE["model"] or ""
    _TRANSLATE_CACHE["probed"] = True
    env = os.environ.get("VITUAL_TRANSLATE_MODEL", "").strip()
    have = _ollama_model_names()
    if env:
        hit = next((c for c in have if c == env or c.split(":")[0] == env.split(":")[0]), None)
        _TRANSLATE_CACHE["model"] = hit or ""      # 显式指定但未装 → 空,不回退
    else:
        hit = next((c for c in have if "translat" in c.lower()), None)
        _TRANSLATE_CACHE["model"] = hit or ""
    return _TRANSLATE_CACHE["model"] or ""

def _translate_to_zh(q):
    model = _translate_model()
    if not model:
        return ""
    try:
        # keep_alive 与 embed 一致(默认 30m):否则 translategemma 被并发任务挤出后,
        # 下一次跨语查询要冷加载,拖累含英文查询的检索门禁时序。
        ka = os.environ.get("VITUAL_EMBED_KEEP_ALIVE", "30m")
        r = _http_json(_embed_url() + "/api/generate", timeout=60,
                       payload={"model": model,
                                "prompt": "Translate the following text into Simplified Chinese. "
                                          "Output only the translation, no explanation or quotes.\n\n" + q,
                                "stream": False, "keep_alive": ka})
        return (r.get("response") or "").strip().strip("\"' \n")
    except Exception:
        return ""

def _maybe_translate(q):
    """跨语桥接:英文/非中文查询先译中,再中英合并扩展,让强词法 + 稠密混合检索双命中
    (词法对中文文档、稠密对中文查询都更强)。中文查询(含 CJK)原样返回——
    门禁 16 句中文查询不受影响。无翻译模型时返回原查询(零回归)。"""
    if not q or _has_cjk(q) or not _translate_model():
        return q
    zh = _translate_to_zh(q)
    return (zh + " " + q) if zh else q


# ---------- 收藏(与素材本体解耦的置顶标记;索引重建/扫描不丢) ----------
def add_favorite(mid):
    con = _con()
    con.execute("INSERT OR IGNORE INTO favorites(mid, created_at) VALUES(?,?)",
                (mid, time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())))
    con.commit(); con.close()
    bump_generation()             # 收藏影响置顶与「仅看收藏」,缓存需失效


def remove_favorite(mid):
    con = _con()
    con.execute("DELETE FROM favorites WHERE mid=?", (mid,))
    con.commit(); con.close()
    bump_generation()


def favorite_ids():
    """返回收藏集合,供 search 批量打标(避免逐条查询 N+1)。"""
    con = _con()
    rows = con.execute("SELECT mid FROM favorites").fetchall()
    con.close()
    return {r[0] for r in rows}


def _facet_filter(rows, form="", topic="", usage=""):
    """受控词表分面筛选(内容形式/题材/用途),与前端历史语义严格一致。

    2026-11-13 起从「前端拉全表再本地 filter」下沉到服务端:大库下不再把整库
    JSON 拉到浏览器,分页也由服务端在**筛选之后**完成,count 与 list 口径一致。
    """
    if not (form or topic or usage):
        return rows
    if form:
        desc = set(FORM_DESCENDANTS.get(form) or [form])
        rows = [m for m in rows if (m.get("form") or "") in desc]
    if topic:
        leaves = TOPIC_DESCENDANTS.get(topic) or [topic]
        leaves = set(leaves)
        usage_leaves = leaves & set(USAGES)   # 同名叶子(如「影视」)按 usage 兜底
        rows = [m for m in rows
                if any(t.strip() in leaves for t in (m.get("topics") or "").split(","))
                or (usage_leaves and any(u.strip() in usage_leaves
                                         for u in (m.get("usage") or "").split(",")))]
    if usage:
        rows = [m for m in rows
                if usage in [u.strip() for u in (m.get("usage") or "").split(",")]]
    return rows


def search(q="", kind="", tag="", limit=None, offset=0, mode="auto", sort="", favorites_only=False,
           form="", topic="", usage=""):
    """检索:自然语言问句 → 排序后返回,支持分页。
    mode="auto"     有 embedding 模型且素材已建向量 → 稠密+词法混合;
                    否则纯词法加权(与旧行为一致)
    mode="lexical"  强制词法;mode="semantic" 强制语义(无向量时自动回退词法)
    limit=None 表示不分页;offset 在排序之后生效(全局偏移,非页内)。
    sort=""         默认相关性/时间序;q 存在时=相关性,无 q=时间倒序。
                    显式指定 "newest"/"oldest"/"name"/"size" 时覆盖相关性排序
                    (DAM 面板的排序控件;在分页之前生效,全库级排序)。
    favorites_only=True 只看收藏;收藏始终置顶(稳定排序,favorite 在最前)。
    form/topic/usage     受控词表分面,在分页**之前**过滤(服务端筛选,不再前端拉全表)。"""
    _t0 = time.perf_counter()
    q = _maybe_translate(q)
    ck = (q, kind, tag, limit, offset, mode, sort, favorites_only, form, topic, usage)
    # 检索结果缓存:默认开(重复查询省去整条 ranking + embedding 重算),
    # 受 TTL(默认 30s, VITUAL_CACHE_TTL 可调)与代际(HUB_GENERATION,写操作即失效)双重约束,
    # 既快又不会在删/增后返回陈旧结果。设 VITUAL_CACHE_SEARCH=0 可关。
    _cache_on = os.environ.get("VITUAL_CACHE_SEARCH", "1") != "0"
    _cache_ttl = float(os.environ.get("VITUAL_CACHE_TTL", "30"))
    if _cache_on:
        _cached = _SEARCH_CACHE.get(ck)
        if _cached is not None:
            _cts, _cgen, _hit = _cached
            if (time.time() - _cts) < _cache_ttl and _cgen == HUB_GENERATION:
                obs.record("search", duration_ms=0.0, ok=True,
                           zero_hit=not _hit, mode=mode, cached=True)
                # 返回副本:server.py 会给每行补 thumb/missing 字段,直接返回缓存对象
                # 会让外部修改污染缓存(封面稍后生成时旧标记会残留)。
                return [dict(m) for m in _hit]
    rows, _ = _ranked(q, kind, tag, mode)
    rows = _facet_filter(rows, form, topic, usage)   # 分面先过滤,再分页
    fav = favorite_ids()                      # 一次取全部收藏,避免 N+1
    for m in rows:
        m["favorite"] = m.get("id") in fav    # 后端打标,前端据此渲染星标 + 置顶
    if q:
        rows = [_mark_hit(q, m) for m in rows]
    if favorites_only:
        rows = [m for m in rows if m.get("favorite")]
    if sort in ("newest", "oldest", "name", "size"):
        if sort == "name":
            rows = sorted(rows, key=lambda m: (m.get("name") or "").lower())
        elif sort == "size":
            rows = sorted(rows, key=lambda m: m.get("size") or 0, reverse=True)
        else:
            key = lambda m: m.get("created_at") or ""        # noqa: E731
            rows = sorted(rows, key=key, reverse=(sort == "newest"))
    # 收藏始终置顶:稳定排序(favorite 在最前),组内保持当前 sort/相关性顺序。
    # 必须位于 offset/limit 切片之前,否则收藏会被分页截到后面。
    rows = sorted(rows, key=lambda m: 0 if m.get("favorite") else 1)
    if offset > 0 or limit is not None:
        end = None if limit is None else offset + limit
        rows = rows[offset:end]
    if _cache_on:
        if len(_SEARCH_CACHE) < 2000:        # 简易内存缓存(同查询重复率不低,省重算)
            _SEARCH_CACHE[ck] = (time.time(), HUB_GENERATION, [dict(m) for m in rows])
            _cache_persist()                 # 开启持久化时落盘
    # 指标埋点:检索延迟 + 零命中率(§8 G 维度)。埋点失败绝不影响检索本身。
    obs.record("search", duration_ms=(time.perf_counter() - _t0) * 1000.0,
               ok=True, zero_hit=not rows, mode=mode, cached=False)
    return rows


# ---------- 查询结果缓存(可选,默认关;§15.2 生产 RAG 的语义缓存思路本地版) ----------
_CACHE_PATH = os.path.join(INDEX_DIR, "search_cache.pkl")


def _cache_load():
    if not os.environ.get("VITUAL_CACHE_PERSIST"):
        return {}
    try:
        with open(_CACHE_PATH, "rb") as f:
            data = pickle.load(f)
        # 只保留 (ts, gen, rows) 三元组,旧格式(直接存 rows)丢弃,避免访问时报错
        if isinstance(data, dict):
            return {k: v for k, v in data.items()
                    if isinstance(v, tuple) and len(v) == 3}
        return {}
    except Exception:
        return {}


def _cache_persist():
    if not os.environ.get("VITUAL_CACHE_PERSIST"):
        return
    try:
        with open(_CACHE_PATH, "wb") as f:
            pickle.dump(dict(_SEARCH_CACHE), f)
    except Exception:
        pass


_SEARCH_CACHE = _cache_load() if os.environ.get("VITUAL_CACHE_PERSIST") else {}


# 长文档父子分块:除库内 description 外,这些扩展名的「关联文本文件」也参与分块检索
# (对应 §15.2:把 .md/笔记/字幕文本本身也做成可检索的子块,而非只看元数据)。
_TEXT_EXT = (".md", ".txt", ".srt", ".ass", ".vtt", ".json", ".csv", ".py",
            ".yaml", ".yml", ".toml", ".log")


def _material_text(m):
    """素材可检索的全文:库内 description + 关联文本文件内容(若 external_path/rel_path
    指向可读文本文件)。
    媒体文件本身不读,只取文本类。只读、不写、不越权。
    注:这是**全文(长文档分块检索)**通道,与主排序 `_score` 不同——`_score` 只按
    name/tags/description 计分(OCR 另走独立的 0.35 低权重通道),故此处收录 OCR
    sidecar 不会稀释主排序(240 条批量 OCR 后 ndcg 0.84→0.80 的稀释源是 description
    列被写入 OCR,已由"OCR 只落 sidecar + 低权重通道"解决)。"""
    parts = [(m.get("description") or "").strip()]
    p = m.get("external_path") or ""
    if not p:
        rp = m.get("rel_path", "")
        if rp and not os.path.isabs(rp):
            p = os.path.join(HUB, rp)
    if p and p.lower().endswith(_TEXT_EXT) and os.path.isfile(p):
        try:
            with open(p, "r", encoding="utf-8", errors="ignore") as f:
                parts.append(f.read())
        except Exception:
            pass
    sc = ocr_sidecar_path(m.get("id", ""))
    if sc and os.path.isfile(sc):
        try:
            with open(sc, "r", encoding="utf-8", errors="ignore") as f:
                parts.append(f.read())
        except Exception:
            pass
    vsc = visual_sidecar_path(m.get("id", ""))
    if vsc and os.path.isfile(vsc):
        try:
            with open(vsc, "r", encoding="utf-8", errors="ignore") as f:
                parts.append(f.read())
        except Exception:
            pass
    asc = asr_sidecar_path(m.get("id", ""))
    if asc and os.path.isfile(asc):
        try:
            with open(asc, "r", encoding="utf-8", errors="ignore") as f:
                parts.append(f.read())
        except Exception:
            pass
    at = _autotags_text(m.get("id", ""))
    if at:
        parts.append(at)
    return "\n".join(x for x in parts if x)


def _split_chunks(text, size=140, overlap=30):
    """把长文本切成 ~size 字符的子块(父子分块思想:子块精检、父块=整素材)。
    先按段落/换行切,段落超长再按句末标点/空格切;overlap 让边界语义不丢。"""
    if not text or not text.strip():
        return []
    paras = [p.strip() for p in re.split(r"\n+", text) if p.strip()]
    chunks, buf = [], ""
    def flush():
        nonlocal buf
        if buf:
            chunks.append(buf); buf = ""
    for p in paras:
        if len(buf) + len(p) <= size:
            buf = (buf + "\n" + p).strip()
            continue
        flush()
        if len(p) <= size:
            chunks.append(p); continue
        for piece in re.split(r"(?<=[。！？!?；;])", p):
            piece = piece.strip()
            if not piece:
                continue
            if len(piece) <= size:
                chunks.append(piece)
            else:
                step = max(1, size - overlap)
                for i in range(0, len(piece), step):
                    chunks.append(piece[i:i + size])
    flush()
    return chunks


def chunk_score(qt, m):
    """对单个素材做父子分块打分:把全文(description+关联文本文件)切成子块,
    词法匹配每个子块,返回最佳子块得分。供 chunk_search 复用。"""
    best = 0.0
    for c in _split_chunks(_material_text(m)):
        sc = _score(qt, {"description": c})        # 复用加权打分(只看子块文本)
        if sc > best:
            best = sc
    return best


def chunk_search(q, limit=10, kind="", tag=""):
    """长文档父子分块检索(对应 §15.2 生产 RAG 的 Parent-Child 分块):
    对每个素材的全文(description + 关联文本文件,见 `_material_text`)做子块切分,
    词法匹配子块,返回命中的素材(按最佳子块得分降序)。适合在长笔记/字幕文本里
    按段落精准命中,而非整段模糊匹配。纯只读、零副作用;由 MCP `chunk_search_materials` 暴露。"""
    qt = _tokens(q)
    if not qt:
        return []
    con = _con(); con.row_factory = sqlite3.Row
    sql = ("SELECT id,name,description,tags,kind,rel_path,ai_tags,size,ext,location,"
           "external_path FROM materials WHERE 1=1")
    params = []
    if kind:
        sql += " AND kind=?"; params.append(kind)
    if tag:
        sql += " AND tags LIKE ?"; params.append(f"%{tag}%")
    rows = con.execute(sql, params).fetchall(); con.close()
    hits = []
    for m in rows:
        m = dict(m)                     # sqlite3.Row 无 .get(),统一转 dict 供 _material_text/_score 使用
        s = chunk_score(qt, m)
        if s > 0:
            hits.append((s, m))
    hits.sort(key=lambda x: -x[0])
    return [dict(r) for _, r in hits[:limit]]


def count_materials(q="", kind="", tag="", mode="auto", favorites_only=False,
                    form="", topic="", usage=""):
    """当前条件下的命中总数(配合分页使用;语义模式下与排序结果集一致)。

    无 q 且非仅收藏、无分面时走轻量 SQL COUNT(*),避免为拿总数而重跑整条 ranking
    管线(含语义 embedding)——这是 /api/count 此前的主要性能坑。
    有分面时复用同一条 search/_facet_filter 路径,保证 total 与分页列表口径严格一致
    (否则前端会出现「有总数但翻页空」)。昂贵的 ranking 由 _RANK_CACHE 共享。
    """
    if form or topic or usage:
        return len(search(q, kind, tag, limit=None, mode=mode,
                          favorites_only=favorites_only,
                          form=form, topic=topic, usage=usage))
    q = (q or "").strip()
    if not q and not favorites_only:
        con = _con()
        try:
            wheres, params = [], []
            if kind:
                wheres.append("kind=?")
                params.append(kind)
            if tag:
                wheres.append("tags LIKE ?")
                params.append("%" + tag + "%")
            sql = "SELECT COUNT(*) FROM materials"
            if wheres:
                sql += " WHERE " + " AND ".join(wheres)
            return con.execute(sql, params).fetchone()[0]
        finally:
            con.close()
    rows = _ranked(q, kind, tag, mode)[0]
    if favorites_only:
        fav = favorite_ids()
        rows = [m for m in rows if m.get("id") in fav]
    return len(rows)


# ---------- 语义检索(本地 ollama embedding,零依赖) ----------
_EMBED_CACHE = {"probed": False, "model": "", "url": "", "ok": False, "err": ""}


def _embed_url():
    return os.environ.get("VITUAL_EMBED_URL", "http://127.0.0.1:11434").rstrip("/")


def _http_json(url, payload=None, timeout=90):
    import urllib.request
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data,
                                 headers={"Content-Type": "application/json"} if data else {})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


# ---------- 可选 stage-2 重排(cross-encoder reranker) ----------
def _ollama_rerank(q, docs, model=None):
    """可选 stage-2 重排:本地 ollama cross-encoder reranker(如 bge-reranker-v2-m3)。

    调用 ollama `/api/rerank`,返回按相关性降序的文档下标列表;任何异常(未配模型 /
    模型不存在 / 服务没起)都返回 None —— 调用方据此跳过重排,降级为原 RRF 融合结果。
    这是生产 RAG 的标准二阶段:bi-encoder 召回 Top-N → cross-encoder 精排 Top-K。
    默认不启用,需设 VITUAL_RERANK_MODEL 才生效,零模型依赖下对旧行为零影响。"""
    model = model or os.environ.get("VITUAL_RERANK_MODEL", "").strip()
    if not model or not docs:
        return None
    try:
        r = _http_json(_embed_url() + "/api/rerank",
                       {"model": model, "query": q, "documents": docs,
                        "top_n": len(docs)}, timeout=60)
        order = sorted(r.get("results", []), key=lambda x: -x.get("relevance_score", 0))
        return [x["index"] for x in order]
    except Exception:
        return None


def _rerank_dir():
    """本地 reranker ONNX 模型目录(models/rerank;model.onnx + model.onnx_data + tokenizer.json)。"""
    return os.path.join(HUB, "models", "rerank")


def onnx_rerank_available(refresh=False):
    """本地 bge-reranker-v2-m3 ONNX 是否就位(文件级探测,毫秒级,不加载模型)。"""
    d = _rerank_dir()
    return (os.path.isfile(os.path.join(d, "model.onnx"))
            and os.path.isfile(os.path.join(d, "model.onnx_data"))
            and os.path.isfile(os.path.join(d, "tokenizer.json")))


def rerank_status():
    """重排链路状态(auto/lexical/ollama/onnx/关闭),供 CLI/状态栏展示。"""
    env = os.environ.get("VITUAL_RERANK_MODEL", "").strip()
    if env == "__none__":
        return {"mode": "off", "available": False}
    if env == "lexical":
        return {"mode": "lexical", "available": True}
    if env and env not in ("", "auto"):
        return {"mode": "ollama", "model": env, "available": True}
    if onnx_rerank_available():
        return {"mode": "onnx", "model": "bge-reranker-v2-m3", "available": True,
                "dir": _rerank_dir()}
    return {"mode": "none", "available": False,
            "hint": "models/rerank 缺 model.onnx/model.onnx_data/tokenizer.json"}


def _ollama_rerank_fallback_model():
    """ONNX rerank 失败时回退用的 ollama cross-encoder 模型名；无则空(再退 RRF)。

    优先 VITUAL_RERANK_FALLBACK 指定；否则探 ollama 已装的第一个 rerank 模型。
    """
    m = os.environ.get("VITUAL_RERANK_FALLBACK", "").strip()
    if m:
        return m
    try:
        for n in _ollama_model_names():
            if "rerank" in n.lower():
                return n
    except Exception:
        pass
    return ""


# 常驻重排子进程(模型只加载一次,跨查询/跨检索复用;详见 rerank_runner.py 协议)。
_RERANK_PROC = None
_RERANK_LOCK = None


def _rerank_lock():
    global _RERANK_LOCK
    if _RERANK_LOCK is None:
        import threading
        _RERANK_LOCK = threading.Lock()
    return _RERANK_LOCK


def _get_rerank_proc(py, runner):
    global _RERANK_PROC
    if _RERANK_PROC is not None:
        if _RERANK_PROC.poll() is None:   # 还活着就复用
            return _RERANK_PROC
        _RERANK_PROC = None
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    flags = 0x08000000 if os.name == "nt" else 0
    try:
        # text=True + encoding=utf-8 + bufsize=1 = 行缓冲且统一 UTF-8(中文 Windows 默认
        # cp936 会把中文 JSON 写成 GBK 字节,子进程 sys.stdin 按 utf-8 解码即 UnicodeDecodeError
        # 崩溃,必须两端显式 UTF-8);stderr 丢弃避免满管道死锁
        p = subprocess.Popen([py, runner], stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             env=env, creationflags=flags,
                             text=True, encoding="utf-8", bufsize=1)
    except Exception:
        return None
    _RERANK_PROC = p
    return p


def _kill_rerank_proc():
    global _RERANK_PROC
    p = _RERANK_PROC
    _RERANK_PROC = None
    if p is not None:
        try:
            p.stdin.close()
        except Exception:
            pass
        try:
            p.kill()
        except Exception:
            pass
        try:
            p.wait(timeout=5)
        except Exception:
            pass


def _onnx_rerank(q, docs, timeout=600):
    """本地 cross-encoder 重排:常驻 rerank_runner.py 子进程(SP venv onnxruntime + tokenizers)。

    返回按相关性降序的文档下标列表;任何异常都返回 None(调用方降级为原 RRF 融合)。
    文本经 **stdin 单行 JSON** 传入——60 条 × 1.2KB 会超 Windows 32KB argv 上限,不能用命令行传。

    2026-11-09 改为**常驻进程**:早期每次重排都 `subprocess.run` 一个全新子进程并冷加载
    560MB 模型,单次语义检索(含 rerank 的 mode=auto)因此延迟 ~15–25s,检索回归门禁也受牵连
    逼近 300s 超时。现复用一个长活子进程,模型仅在首请求加载一次,后续请求只做推理。"""
    py = _clip_python()
    runner = os.path.join(HUB, "rerank_runner.py")
    if not py or not os.path.isfile(runner) or not docs:
        return None
    req = json.dumps({"query": q, "texts": list(docs)}, ensure_ascii=False)
    with _rerank_lock():
        p = _get_rerank_proc(py, runner)
        if p is None:
            return None
        try:
            p.stdin.write(req + "\n")
            p.stdin.flush()
            line = p.stdout.readline()
            if not line:                       # 进程中途挂了 → 清理并重 spawn 一次重试
                _kill_rerank_proc()
                p = _get_rerank_proc(py, runner)
                if p is None:
                    return None
                p.stdin.write(req + "\n")
                p.stdin.flush()
                line = p.stdout.readline()
                if not line:
                    return None
            r = json.loads(line.strip())
        except Exception:
            _kill_rerank_proc()
            return None
    scores = r.get("scores")
    if r.get("error") or not isinstance(scores, list) or len(scores) != len(docs):
        return None
    return sorted(range(len(docs)), key=lambda i: -float(scores[i]))


def _lexical_rerank(q, docs, model=None):
    """内置离线 reranker(无需 ollama/cross-encoder):按「查询词在文档中的加权命中数」对候选重排。

    这是 stage-2 重排管线的**离线可用弱基线**——用于验证二阶段架构本身、以及在拿不到
    cross-encoder 时给出一个可跑的 A/B 对照组。它本质是「更强的词法重排」,无法像
    cross-encoder 那样建模查询-文档交互,故真目标仍是设 VITUAL_RERANK_MODEL=bge-reranker-v2-m3
    走 `_ollama_rerank`。任何异常都返回 None(降级为原 RRF 融合)。"""
    qt = _tokens(q)
    if not qt or not docs:
        return None
    scored = []
    for d in docs:
        dt = set(_tokens(d))
        scored.append(sum(_tok_w(t) for t in qt if t in dt))
    return sorted(range(len(docs)), key=lambda i: -scored[i])


def embed_probe(refresh=False):
    """探测本地 embedding 能力:ollama 是否有 embedding 模型。
    结果缓存(_EMBED_CACHE),避免每次检索都探测。"""
    if _EMBED_CACHE["probed"] and not refresh:
        return _EMBED_CACHE
    _EMBED_CACHE.update(probed=True, ok=False, model="", url=_embed_url(), err="")
    want = os.environ.get("VITUAL_EMBED_MODEL", "").strip()
    try:
        tags = _http_json(_embed_url() + "/api/tags", timeout=8)
    except Exception as e:              # 服务没起 / 端口不通 → 明确记下原因
        _EMBED_CACHE["err"] = f"{type(e).__name__}: {e}"
        return _EMBED_CACHE
    cands = []
    for m in tags.get("models", []):
        caps = m.get("capabilities") or []
        if "embedding" in caps or (m.get("name", "").split(":")[0] in ("nomic-embed-text", "bge-m3", "mxbai-embed-large")):
            cands.append(m["name"])
    if want:
        # 显式指定优先;名称可省略 tag(ollama 会补 :latest)
        hit = next((c for c in cands if c == want or c.split(":")[0] == want), None)
        if hit:
            cands = [hit] + [c for c in cands if c != hit]
        else:
            cands = [want] + cands
    elif cands:
        # 未显式指定时,优先多语模型(bge-m3 对本库中文查询更友好),
        # 否则退回 nomic 等英文单语模型。语义在此库只作"词法未命中时的召回兜底"。
        pref = [c for c in cands if c.split(":")[0] == "bge-m3"]
        if pref:
            cands = pref + [c for c in cands if c not in pref]
    if cands:
        _EMBED_CACHE.update(ok=True, model=cands[0])
    return _EMBED_CACHE


def _ollama_exe():
    """定位 ollama 可执行文件:环境变量 → PATH → Windows 默认安装位。没有则 None。"""
    import shutil
    env = os.environ.get("VITUAL_OLLAMA", "").strip()
    if env and os.path.isfile(env):
        return env
    got = shutil.which("ollama")
    if got:
        return got
    if os.name == "nt":
        cand = os.path.expandvars(r"%LOCALAPPDATA%\Programs\Ollama\ollama.exe")
        if os.path.isfile(cand):
            return cand
        return None
    p = os.path.expanduser("~/.local/bin/ollama")
    return p if os.path.isfile(p) else None


def ensure_ollama(timeout=15):
    """语义检索依赖本地 ollama;服务没起时尽力自动拉起(实测:重启电脑后模型服务
    不会自己回来,语义检索会静默降级成词法)。成功/本就在线 → ok=True;
    失败不抛错,检索层会自动回退词法,面板状态栏会如实显示「未启用」。"""
    if embed_probe(refresh=True)["ok"]:
        return embed_probe()
    exe = _ollama_exe()
    if not exe:
        return embed_probe()
    flags = 0x08000000 if os.name == "nt" else 0          # CREATE_NO_WINDOW
    try:
        subprocess.Popen([exe, "serve"], stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, creationflags=flags)
    except OSError:
        return embed_probe()
    import time as _t
    deadline = _t.time() + timeout
    while _t.time() < deadline:
        _t.sleep(0.5)
        if embed_probe(refresh=True)["ok"]:
            break
    return embed_probe()


# ---------- 自动打标(本地 LLM,零外部依赖) ----------
def chat_models():
    """列出 ollama 中具备「生成」能力的模型(排除仅 embedding 的)。无则空列表。

    用途:自动打标走本地 LLM 生成描述/标签;离线、无 API key。没有 chat 模型时
    调用方应优雅跳过(见 auto_tag_material 的 skipped 状态),不抛错、不阻断检索。
    排序:VITUAL_CHAT_MODEL 优先;其次 qwen* 优于 gemma*(E2E: gemma4:e2b 常吐非法 JSON)。
    """
    try:
        tags = _http_json(_embed_url() + "/api/tags", timeout=8)
    except Exception:
        return []
    out = []
    for m in tags.get("models", []):
        caps = m.get("capabilities") or []
        if "embedding" in caps:          # 只做向量的模型不能生成文本
            continue
        out.append(m["name"])
    prefer = (os.environ.get("VITUAL_CHAT_MODEL") or "").strip()
    def _rank(name):
        n = (name or "").lower()
        if prefer and n == prefer.lower():
            return (0, n)
        if n.startswith("qwen"):
            return (1, n)
        if "gemma" in n:
            return (3, n)
        return (2, n)
    out.sort(key=_rank)
    return out


def _safe_json(s):
    """尽力从模型输出里解析出第一个 JSON 对象(去 ```围栏/控制符/尾逗号)。"""
    if not s:
        return None
    s = s.strip()
    if s.startswith("```"):
        s = re.sub(r"^```[a-zA-Z]*\n?", "", s)
        s = re.sub(r"\n?```$", "", s).strip()
    try:
        return json.loads(s)
    except Exception:
        pass
    m = re.search(r"\{.*\}", s, re.S)
    if m:
        try:
            return json.loads(m.group(0))
        except Exception:
            return None
    return None


def _build_tag_prompt(m):
    p = m.get("external_path") or m.get("rel_path") or ""
    dirs = [d for d in os.path.dirname(p).replace("\\", "/").split("/") if d][-3:]
    return (
        "你是多媒体素材库的管理员。请为一则素材提炼元数据。\n"
        f"文件名: {m.get('name', '')}\n"
        f"类型: {m.get('kind', '')}\n"
        f"已有标签: {m.get('tags', '')}\n"
        f"所在目录: {' / '.join(dirs)}\n"
        f"已有描述: {(m.get('description') or '').strip()}\n\n"
        "用一行 JSON 回复(不要解释、不要 markdown 围栏):\n"
        '{"desc": "<中文短描述,≤40字,说明这是什么/用于什么>", '
        '"tags": ["<英文小写标签1>", ...最多8个]}\n'
        "标签只用素材库已有的英文词(dehardsub/deblur/codeformer/segment/bilibili/"
        "subs/out/fixed...),不要造中文标签,也不要重复已有标签。")


# ---------- LLM 标签归一化护栏 ----------
# 防止 LLM 输出通用/噪声标签污染 tags(词法检索打分源)。
# 见 2026-09-27/09-28 复盘: video/媒体/场景/人物 等通用标签会沦为词法噪声,拖垮 P@5。
_LLM_TAG_STOP = {
    # 语言/通用空标签(中英文)
    "video","videos","media","multimedia","footage","clip","clips","scene","scenes",
    "content","raw","person","people","character","characters","render","renders",
    "material","materials","asset","assets","sample","samples","file","files",
    "image","images","photo","photos","picture","pictures","audio","movie","movies",
    "test","testing","demo","example","unknown","none","null","untitled","new","old",
    "素材","视频","媒体","片段","场景","内容","人物","画面","渲染","测试","笔记",
    "说明","预览","其他","无","空","默认","通用","杂","资料","文件","图片","照片",
    # 通用动词/状态词(对检索无区分度,纯噪声)
    "type","fix","fixed","fast","verify","verified","review","check","result",
    "output","processed","final","clean","cleaned","enhanced","upscaled","restored",
    "model","ai","tool","auto","batch","good","bad","best","high","low","quality",
}
_LLM_TAG_MAX = 6          # 单条最多保留的 LLM 标签数
_LLM_TAG_MAX_LEN = 20     # 单标签最大长度(超长视为噪声/句子)
AUTOTAG_BACKUP = os.path.join(INDEX_DIR, "autotag_backup.json")


def _normalize_llm_tags(raw):
    """把 LLM 返回的任意标签规整为安全、可用的 token。

    - 小写、下划线/空格转连字符,仅保留 [a-z0-9 中文 -]
    - 丢弃停用词/通用噪声标签、type:/sp/job: 等系统溯源标签、过长(>20)与超量(>6)标签
    - 去重保序"""
    out, seen = [], set()
    for t in (raw or []):
        if not t:
            continue
        s = str(t).strip().lower().replace("_", "-").replace(" ", "-")
        s = "".join(ch for ch in s
                    if ch == "-" or (ch.isascii() and ch.isalnum())
                    or ("\u4e00" <= ch <= "\u9fff"))
        if not s or s in seen or s in _LLM_TAG_STOP:
            continue
        # 拦掉系统溯源标签(sp / type / job 前缀)。注意上面的字符过滤会剥掉冒号,
        # 故必须用无冒号前缀匹配(否则 job:fetch→jobfetch 会漏过)。
        if s == "sp" or s.startswith(("type", "job")):
            continue
        if len(s) > _LLM_TAG_MAX_LEN:
            continue
        seen.add(s)
        out.append(s)
        if len(out) >= _LLM_TAG_MAX:
            break
    return out


def auto_tag_material(m, dry=False, model=None, models=None):
    """用本地 LLM 为单条素材生成描述+英文标签。

    返回 dict: status ∈ ok|dry|skipped|error|parse_error。
    - 无 chat 模型 → skipped(不调网络、不抛错)
    - dry=True 只返回模型建议,不写库
    - 写库策略:描述仅在原文为空或过短(<20字)时覆盖;标签经归一化护栏后追加去重,
      保留 sp|/type: 等既有溯源标签不动。"""
    if models is None:
        models = chat_models()
    if not models:
        return {"id": m["id"], "status": "skipped", "reason": "no_chat_model"}
    model = model or models[0]
    try:
        r = _http_json(_embed_url() + "/api/generate", timeout=90,
                       payload={"model": model, "prompt": _build_tag_prompt(m),
                                "format": "json", "stream": False})
    except Exception as e:
        return {"id": m["id"], "status": "error", "reason": f"{type(e).__name__}: {e}"}
    data = _safe_json((r.get("response") or "").strip())
    if not data:
        return {"id": m["id"], "status": "parse_error", "raw": (r.get("response") or "")[:200]}
    desc = (data.get("desc") or "").strip()
    tags = _normalize_llm_tags(data.get("tags"))
    if dry:
        return {"id": m["id"], "status": "dry", "desc": desc, "tags": tags}
    cur = get_material(m["id"])
    cur_desc = (cur.get("description") or "").strip()
    new_desc = desc if (not cur_desc or len(cur_desc) < 20) else cur_desc
    # LLM 标签写入独立列 ai_tags(供 Agent/MCP 读取),绝不污染词法打分用的 tags。
    cur_ai = [t.strip() for t in (cur.get("ai_tags") or "").split(",") if t.strip()]
    added = []
    for t in tags:
        if t not in cur_ai:
            cur_ai.append(t)
            added.append(t)
    _update_material(m["id"], description=new_desc, ai_tags=",".join(cur_ai))
    log_history("app", "auto_tag", m["id"],
                f"ai_tags+={added!r}; desc={'set' if new_desc == desc and desc else 'kept'}")
    return {"id": m["id"], "status": "ok", "desc": new_desc, "added_tags": added}


def auto_tag_all(limit=0, dry=False, model=None, backup=True):
    """批量为全部素材打标。没有 chat 模型时整批 skipped(秒回,不调网络)。

    写库前自动快照各素材 (tags, ai_tags) 到 AUTOTAG_BACKUP(仅当备份不存在时,
    避免覆盖更早基线),可用 autotag_undo() 回滚本次写入。dry 模式不写库、不备份。"""
    models = chat_models()
    ms = all_materials()
    if limit:
        ms = ms[:limit]
    if not dry and backup and models and not os.path.exists(AUTOTAG_BACKUP):
        try:
            snap = {m["id"]: {
                "tags": (get_material(m["id"]) or {}).get("tags", "") or "",
                "ai_tags": (get_material(m["id"]) or {}).get("ai_tags", "") or "",
            } for m in ms}
            with open(AUTOTAG_BACKUP, "w", encoding="utf-8") as f:
                json.dump(snap, f, ensure_ascii=False)
        except (OSError, ValueError):
            pass
    return [auto_tag_material(m, dry=dry, model=model, models=models) for m in ms]


def autotag_undo():
    """回滚最近一次 auto_tag_all 写入的标签:从 AUTOTAG_BACKUP 恢复各素材
    (tags, ai_tags),然后删除备份文件。非破坏式,不动描述;没有备份时返回 0。"""
    if not os.path.exists(AUTOTAG_BACKUP):
        return 0
    try:
        with open(AUTOTAG_BACKUP, "r", encoding="utf-8") as f:
            snap = json.load(f)
    except (OSError, ValueError):
        return 0
    n = 0
    for mid, rec in snap.items():
        cur = get_material(mid)
        if not cur:
            continue
        if isinstance(rec, dict):
            bak_tags = rec.get("tags", "") or ""
            bak_ai = rec.get("ai_tags", "") or ""
        else:  # 兼容旧格式(仅 tags 字符串)
            bak_tags, bak_ai = (rec or ""), ""
        changed = False
        if (cur.get("tags") or "") != bak_tags:
            changed = True
        if (cur.get("ai_tags") or "") != bak_ai:
            changed = True
        if changed:
            _update_material(mid, tags=bak_tags, ai_tags=bak_ai)
            n += 1
    try:
        os.remove(AUTOTAG_BACKUP)
    except OSError:
        pass
    return n


# ---------- 规则打标(离线、确定性、零模型) ----------
# 关键词 → 英文标签。只加「有区分度、type: 未覆盖」的语义标签;
# 不复制 type:render/media/test/notes 等(会沦为词法打分噪声,见 2026-09-27 回归复盘),
# 且 subs 只用真实字幕扩展名(srt/ass/vtt/subs),不用 subtitle/caption(会命中 pipeline 目录名)。
_RULE_TAGS = [
    (("dehardsub", "hardsub"), "dehardsub"),
    (("deblur", "clean", "sharpen"), "deblur"),
    (("segment", "clip", "cut", "slice"), "segment"),
    (("srt", "ass", "vtt", "subs"), "subs"),
    (("cmp", "compare", "对比"), "cmp"),
    (("codeformer", "gfpgan", "face", "restore", "fixed", "修复"), "facefix"),
    (("benchmark", "bench", "基准"), "benchmark"),
    (("bilibili", "b站"), "bilibili"),
    (("combine", "merge", "合成", "合并"), "combine"),
    (("watermark", "logo", "水印", "台标"), "watermark"),
    (("out", "final", "成品", "修好"), "out"),
]

# 主标签 → 中文短描述模板(描述为空时填充)。
_RULE_DESC = {
    "dehardsub": "去字幕、保留背景的素材",
    "deblur": "画面去模糊/增强清晰的素材",
    "segment": "按时间切出的视频片段",
    "subs": "字幕文本(外挂字幕)文件",
    "silent": "无声音轨的画面(视频容器无 audio stream)",
    "audio": "纯音轨/音频文件",
    "cmp": "渲染/处理前后对比结果",
    "facefix": "人脸修复(超分/还原)素材",
    "benchmark": "基准测试视频",
    "bilibili": "B站下载的素材",
    "combine": "合成/合并后的素材",
    "watermark": "含水印/台标的素材",
    "render": "渲染结果",
    "out": "处理完成的成品",
    "probe": "抽帧预览图",
    "test": "测试用素材",
    "media": "媒体素材",
    "notes": "笔记/说明文档",
}


def _rule_scan(m):
    # 只扫素材自身属性(name/tags/description/kind) + 路径 basename,
    # 不扫整条目录树——否则 subtitle_pipeline/mode-renders/outputs 等通用文件夹名
    # 会被 subs/out/media 等关键词误命中,造成全员误标。type: 已表达的 render/media 不重复加。
    parts = [str(m.get(k, "")) for k in ("name", "tags", "description", "kind")]
    p = m.get("external_path") or m.get("rel_path") or ""
    if p:
        parts.append(os.path.basename(p))
    text = " ".join(parts).lower()
    return [tag for keys, tag in _RULE_TAGS if any(k in text for k in keys)]


def rule_tag_material(m, dry=False):
    """离线、确定性的规则打标:从文件名/路径/标签/描述抽英文标签 + 生成中文短描述。
    不依赖任何模型;保留既有标签、仅追加新识别项,描述仅在为空时填充(非破坏式)。"""
    cur = get_material(m["id"])
    cur_tags = [t.strip() for t in (cur.get("tags") or "").split(",") if t.strip()]
    found = _rule_scan(m)
    added = [t for t in found if t not in cur_tags]
    new_tags = cur_tags + added
    cur_desc = (cur.get("description") or "").strip()
    if cur_desc:
        new_desc = cur_desc
    else:
        new_desc = _RULE_DESC.get(found[0], "媒体素材") if found else "媒体素材"
    if dry:
        return {"id": m["id"], "status": "dry", "tags": new_tags, "added": added, "desc": new_desc}
    _update_material(m["id"], description=new_desc, tags=",".join(new_tags))
    log_history("app", "rule_tag", m["id"], f"tags+={added!r}")
    return {"id": m["id"], "status": "ok", "added_tags": added, "desc": new_desc}


def rule_tag_all(limit=0, dry=False):
    """批量规则打标。非破坏式:只追加标签、仅在描述为空时填充。"""
    ms = all_materials()
    if limit:
        ms = ms[:limit]
    return [rule_tag_material(m, dry=dry) for m in ms]


# 规则打标曾写入的全部标签(含早期较宽的 test/media/render/probe/notes);
# 回滚时剥离这些,但保留 bridge 合法写入的 bilibili 等。
_RULE_ADDED_TAGS = {"dehardsub", "deblur", "segment", "subs", "cmp", "facefix",
                    "benchmark", "bilibili", "combine", "watermark", "out",
                    "test", "media", "render", "probe", "notes"}


def rule_tag_cleanup():
    """回滚规则打标:剥离本模块写入的标签(保留 bridge 合法写入的 bilibili 等)。
    非破坏式,不改描述。返回移除的标签总数。"""
    removed = 0
    for m in all_materials():
        cur = get_material(m["id"])
        tags = [t.strip() for t in (cur.get("tags") or "").split(",") if t.strip()]
        new = [t for t in tags if t not in _RULE_ADDED_TAGS or t == "bilibili"]
        if len(new) != len(tags):
            _update_material(m["id"], tags=",".join(new))
            removed += len(tags) - len(new)
    return removed


def embed_texts(texts, model=None):
    """批量取 embedding。失败返回 None(调用方回退词法检索)。
    优先 /api/embed(批量),不支持则退回 /api/embeddings(逐条)。"""
    if not texts:
        return []
    info = embed_probe()
    if not info["ok"]:
        return None
    model = model or info["model"]
    url = _embed_url()
    # keep_alive:模型常驻(默认 30m)——否则并发任务(gemma4 describe 等)挤掉
    # bge-m3 后,每次 embed 都要重载 1.2GB 模型(实测单查 auto 0.1s->35s)。
    ka = os.environ.get("VITUAL_EMBED_KEEP_ALIVE", "30m")
    try:
        r = _http_json(url + "/api/embed", {"model": model, "input": list(texts),
                                            "keep_alive": ka})
        if isinstance(r.get("embeddings"), list) and len(r["embeddings"]) == len(texts):
            return r["embeddings"]
    except Exception:
        pass
    out = []
    for t in texts:                      # 老版本 ollama:逐条
        try:
            r = _http_json(url + "/api/embeddings", {"model": model, "prompt": t,
                                                     "keep_alive": ka})
            out.append(r["embedding"])
        except Exception:
            return None
    return out if len(out) == len(texts) else None


def _embed_prefixes(model=None):
    """按 embedding 模型选指令前缀( document / query )。

    bge-m3 等多语模型用官方 retrieval 指令(否则稠密检索质量严重下滑——
    实测 bge-m3 套 nomic 的 `search_document:`/`search_query:` 前缀时跨语召回很弱,
    相关文档被靠近质心的通用片压住);nomic-embed-text 等英文单语模型用原约定。
    前缀必须文档端与查询端一致,否则余弦不可比。
    """
    if model is None:
        model = embed_probe().get("model", "")
    if "bge" in (model or "").lower():
        return ("Represent this passage for retrieval: ",
                "Represent this sentence for searching relevant passages: ")
    return ("search_document: ", "search_query: ")


def doc_text(m):
    """把一条素材拼成用于 embedding 的文档文本。

    经验要点(实测:库内两两余弦均值会从 0.76 降到更可分的水平):
    1. **去掉模板词** —— `sp` 每条都有,只会把所有向量拉向同一方向;
       `type:`/`lang:`/`job:` 这类维度标签保留(有区分度)。
    2. **文件名/目录名按下划线连字符拆词** —— `clean_lama_writing.mp4` →
       `clean lama writing`,模型才能对上 lama/clean 这些词。
    3. **外部引用的目录段含阶段语义**(dehardsub/deblur/mosaic/probe),取末几段。
    4. **指令前缀按模型自适应**(见 `_embed_prefixes`):bge-m3 用官方 retrieval 指令,
       nomic-embed-text 用英文单语约定(`search_document:`/`search_query:`)。
    """
    stem, ext = os.path.splitext(m.get("name", ""))
    words = re.sub(r"[_\-.]+", " ", stem)
    if ext:
        words += " " + ext.lstrip(".")      # 扩展名也是语义(srt/ass/mp4/png),别丢
    p = m.get("external_path") or m.get("rel_path") or ""
    dirs = [d for d in os.path.dirname(p).replace("\\", "/").split("/") if d]
    stage = re.sub(r"[_\-.]+", " ", " ".join(dirs[-4:]))   # 同样避开工作区前缀(见 _path_tokens)
    tags = [t.strip() for t in (m.get("tags") or "").split(",") if t.strip() and t.strip() != "sp"]
    # 画面 OCR 文本:在这里进语义(稠密)索引。词法侧 _score 的**主字段循环**只按 DB 字段
    # (name/tags/description/rel_path)计分,OCR 另走 0.35 独立低权重通道(见 _score),
    # 不挤占 description 的 1.5 权重——避免自由字幕文本稀释精确 token 排序
    # (实测 240 条批量 OCR 写进 description 后门禁 ndcg 0.84→0.80)。
    ocr = _ocr_text(m.get("id", ""))
    visual = _visual_text(m.get("id", ""))
    asr = _asr_text(m.get("id", ""))
    autotags = _autotags_text(m.get("id", ""))
    parts = [words, " ".join(tags), m.get("description", ""), ocr, visual, asr,
             autotags, m.get("kind", ""), stage]
    doc_p, _ = _embed_prefixes()
    return doc_p + " | ".join(x for x in parts if x)


def _text_sig(t):
    return hashlib.sha1(t.encode("utf-8")).hexdigest()[:16]


def _vec_to_blob(v):
    import array
    a = array.array("f", v)
    return a.tobytes()


def _blob_to_vec(b):
    import array
    a = array.array("f")
    a.frombytes(b)
    return a.tolist()


def build_embeddings(force=False, limit=0, progress=None):
    """增量构建/刷新语义索引。返回统计 dict。无 ollama embedding 模型时返回 available=False。"""
    info = embed_probe(refresh=True)
    if not info["ok"]:
        return {"available": False, "model": "", "total": 0, "embedded": 0, "skipped": 0}
    model = info["model"]
    ms = all_materials()
    con = _con()
    con.row_factory = sqlite3.Row
    have = {r["mid"]: (r["model"], r["sig"]) for r in con.execute(
        "SELECT mid, model, sig FROM embeddings").fetchall()}
    con.close()
    todo = []
    for m in ms:
        txt = doc_text(m)
        sig = _text_sig(txt)
        if not force and have.get(m["id"]) == (model, sig):
            continue
        todo.append((m["id"], txt, sig))
    total = len(ms)
    skipped = total - len(todo)
    if limit:
        todo = todo[:limit]
    done = 0
    for i in range(0, len(todo), 16):
        chunk = todo[i:i + 16]
        vecs = embed_texts([t for _, t, _ in chunk], model=model)
        if vecs is None:
            break
        con = _con()
        for (mid, _t, sig), v in zip(chunk, vecs):
            con.execute("INSERT OR REPLACE INTO embeddings(mid,model,dim,sig,vec,updated_at)"
                        " VALUES(?,?,?,?,?,?)",
                        (mid, model, len(v), sig, _vec_to_blob(v),
                         datetime.datetime.now().isoformat(timespec="seconds")))
        con.commit()
        con.close()
        done += len(chunk)
        if progress:
            progress(done, len(todo))
    return {"available": True, "model": model, "total": total,
            "embedded": done, "skipped": skipped, "pending": len(todo) - done}


def _sync_material_vector(mid):
    """单素材向量同步(语义索引新鲜度闭环,业界 hybrid search 最佳实践:
    vector index 必须与源内容失效联动,否则出现「新 sidecar + 旧向量」的错位召回)。

    触发点:visual/OCR sidecar 写入、update_tags 等 doc_text 组成部分变更后。
    与 build_embeddings 同一套失效判据(doc_text 的 _text_sig 签名),只处理单条,
    开销一次 embed 调用;embed 不可用或失败时静默返回——绝不影响主写路径,
    下次 build_embeddings 仍会兜底。"""
    try:
        info = embed_probe()
        if not info["ok"]:
            return
        m = get_material(mid)
        if not m:
            return
        txt = doc_text(m)
        sig = _text_sig(txt)
        con = _con()
        row = con.execute("SELECT sig FROM embeddings WHERE mid=? AND model=?",
                          (mid, info["model"])).fetchone()
        con.close()
        if row and row[0] == sig:
            return                                    # 内容未变,零成本返回
        vecs = embed_texts([txt], model=info["model"])
        if not vecs:
            return
        con = _con()
        con.execute("INSERT OR REPLACE INTO embeddings(mid,model,dim,sig,vec,updated_at)"
                    " VALUES(?,?,?,?,?,?)",
                    (mid, info["model"], len(vecs[0]), sig, _vec_to_blob(vecs[0]),
                     datetime.datetime.now().isoformat(timespec="seconds")))
        con.commit()
        con.close()
    except Exception:
        pass


def embed_status():
    """语义索引状态:模型 / 已索引数 / 覆盖率。"""
    info = embed_probe()
    con = _con()
    con.row_factory = sqlite3.Row
    n = con.execute("SELECT COUNT(*) c FROM embeddings WHERE model=?", (info["model"],)).fetchone()["c"]
    total = con.execute("SELECT COUNT(*) c FROM materials").fetchone()["c"]
    con.close()
    return {"available": info["ok"], "model": info["model"], "url": info["url"],
            "embedded": n, "total": total, "err": info.get("err", ""),
            "coverage": round(n / total, 3) if total else 0.0}


def _normalize(v):
    import math
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v]


def load_vectors(mids, model):
    if not mids:
        return {}
    out = {}
    con = _con()
    con.row_factory = sqlite3.Row
    q = ("SELECT mid, vec FROM embeddings WHERE model=? AND mid IN (%s)"
         % ",".join("?" * len(mids)))
    for r in con.execute(q, [model] + list(mids)).fetchall():
        out[r["mid"]] = _blob_to_vec(r["vec"])
    con.close()
    return out


def semantic_rank(q, base_rows, lexical_rows=None):
    """稠密 + 词法混合排序,返回 (排序后的结果, 是否真的用了语义)。

    两个关键工程处理:
    * **去均值居中**(mean-centering):句向量普遍各向异性(本库实测两两余弦均值 0.76),
      直接算余弦时"所有东西都像所有东西"。减去语料均值向量后相关/无关才拉得开。
    * **RRF 融合**稠密排名与词法排名,规避两套分数的量纲差异;
      且语料里没做向量的条目仍靠词法参与,不会凭空消失。
    结果集 = 稠密相似度过线的 ∪ 词法命中的(过线阈值可用 VITUAL_EMBED_MIN_COS 调)。
    """
    info = embed_probe()
    if not info["ok"] or not base_rows:
        return (lexical_rows if lexical_rows is not None else base_rows), False
    vecs = load_vectors([m["id"] for m in base_rows], info["model"])
    if not vecs:
        return (lexical_rows if lexical_rows is not None else base_rows), False
    _, q_p = _embed_prefixes(info["model"])
    qv = embed_texts([q_p + q])
    if not qv:
        return (lexical_rows if lexical_rows is not None else base_rows), False

    dim = len(next(iter(vecs.values())))
    ids = list(vecs)
    mean = [0.0] * dim
    for mid in ids:                       # 语料均值向量(用于居中)
        v = vecs[mid]
        for d in range(dim):
            mean[d] += v[d]
    n = len(ids)
    mean = [x / n for x in mean]

    def centered(v):
        return _normalize([v[d] - mean[d] for d in range(dim)])

    qn = centered(qv[0])
    dense = {mid: sum(a * b for a, b in zip(qn, centered(vecs[mid]))) for mid in ids}
    qt = _tokens(q)
    lexical = {m["id"]: _score(qt, m) for m in base_rows}

    def ranks(sc):
        return {k: i for i, k in enumerate(sorted(sc, key=lambda k: -sc[k]))}

    dr, lr = ranks(dense), ranks(lexical)
    BIG = 10 ** 6
    K = int(os.environ.get("VITUAL_RRF_K", "60"))        # RRF 常数
    # 词法权重 >1 的含义:**精确关键词命中永远排在纯语义发现之前**,
    # 语义只负责"词法完全没命中时"的召回(实测该策略兼顾精度与召回)。
    wl = float(os.environ.get("VITUAL_HYBRID_WLEX", "20"))

    def fused(m):
        mid = m["id"]
        return -(wl / (K + lr.get(mid, BIG)) + 1.0 / (K + dr.get(mid, BIG)))

    try:
        min_cos = float(os.environ.get("VITUAL_EMBED_MIN_COS", "0.25"))
    except ValueError:
        min_cos = 0.25
    lex_ids = {m["id"] for m in (lexical_rows if lexical_rows is not None else [])}
    keep = [m for m in base_rows
            if dense.get(m["id"], -1) >= min_cos or m["id"] in lex_ids]
    if not keep:
        return (lexical_rows or []), True

    # 可选 stage-2 重排(cross-encoder):只对召回的 Top-N 精排,其余保持 RRF 顺序附后。
    # 2026-10-10 起默认 auto:models/rerank/model.onnx 存在即走本地 bge-reranker-v2-m3
    # ONNX(rerank_runner.py 子进程,SP venv onnxruntime);无模型自动降级,行为同旧版。
    # VITUAL_RERANK_MODEL="__none__" 显式关闭;="lexical" 内置弱基线;其余值=ollama 模型名。
    rerank_model = os.environ.get("VITUAL_RERANK_MODEL", "").strip()
    if rerank_model == "__none__":
        rerank_model = ""
    elif rerank_model in ("", "auto"):
        rerank_model = "onnx" if onnx_rerank_available() else ""
    if rerank_model:
        top_n = min(len(keep), int(os.environ.get("VITUAL_RERANK_TOP", "60")))
        top, rest = keep[:top_n], keep[top_n:]
        docs = [f"{m.get('name', '')} {m.get('description', '')} "
                f"{m.get('tags', '')} {m.get('ai_tags', '')} "
                f"{_visual_text(m.get('id', ''))[:400]} "
                f"{_ocr_text(m.get('id', ''))[:400]} "
                f"{_asr_text(m.get('id', ''))[:400]}" for m in top]
        if rerank_model == "lexical":
            order = _lexical_rerank(q, docs, rerank_model)   # 内置离线弱基线,无需 ollama
        elif rerank_model == "onnx":
            order = _onnx_rerank(q, docs)    # 本地 bge-reranker-v2-m3(rerank_runner.py)
            if order is None:                # ONNX runner 失败→回退 ollama cross-encoder(若已装)
                fb = _ollama_rerank_fallback_model()
                if fb:
                    order = _ollama_rerank(q, docs, fb)
        else:
            order = _ollama_rerank(q, docs, rerank_model)   # 真目标:ollama cross-encoder
        if order is not None:
            # stage-2 精排生效:直接以重排顺序返回,**不可再用 fused 重排**(否则会覆盖重排结果)
            return [top[i] for i in order] + rest, True

    return sorted(keep, key=fused), True


# 中文 → 语料英文词汇的领域同义词表。
# 必要性:本库元数据是英文(dehardsub/deblur/codeformer/type:subs…),而通常可离线拿到的
# 本地 embedding 模型(nomic-embed-text 等)是**英文单语**,中文问句既匹配不上词法、
# 语义也召不回(实测 P@5=0)。手工维护一张领域词表,秒级生效且完全确定,不依赖大模型。
QUERY_SYNONYMS = {
    # 注意「实体词」与「文件类型词」要分开:
    #   "字幕"        → 指被处理的画面(hardsub/dehardsub),不该把 .srt 顶上来
    #   "字幕文件/文本" → 才指字幕文本本身(srt/ass)
    "字幕": ["subs", "subtitle", "hardsub", "dehardsub"],
    "字幕文件": ["subs", "srt", "ass"],
    "字幕文本": ["subs", "srt", "ass"],
    "文本文件": ["subs", "srt", "ass"],
    "去字幕": ["dehardsub", "hardsub"],
    "软字幕": ["subs", "subtitle"],
    "硬字幕": ["hardsub", "dehardsub"],
    "模糊": ["deblur", "blur"],
    "清晰": ["clean", "deblur"],
    "锐化": ["deblur", "sharpen"],
    "马赛克": ["mosaic"],
    "人脸": ["face", "codeformer", "gfpgan"],
    "修复": ["restore", "codeformer", "fix", "fixed"],
    "增强": ["enhance", "upscale", "esrgan"],
    "对比": ["cmp", "compare", "comparison"],
    "渲染": ["render"],
    "基准": ["benchmark"],
    "探针": ["probe"],
    "片段": ["segments", "segment", "clip"],
    "音频": ["audio", "wav", "m4a"],
    "音轨": ["audio", "wav", "m4a"],
    "无声": ["has_audio:0", "mute", "silent"],
    "无声视频": ["has_audio:0", "silent"],
    "静音": ["has_audio:0", "mute"],
    "静音视频": ["has_audio:0", "silent"],
    "视频": ["video", "mp4"],
    "图片": ["image", "png", "jpg"],
    "笔记": ["notes"],
    "翻译": ["translate", "lang"],
    "下载": ["download"],
    "实例": ["instance"],
    "源文件": ["src", "source"],
    "调试": ["debug", "probe"],
    "画质": ["quality", "cmp", "compare"],              # 画质对比 → 前后对比图
    "结果": ["out", "final"],
    # ↓ 2026-09-26 按语料高频 token 挖掘补充(数据驱动,只收语料里真实存在的词)
    "b站": ["bilibili"],
    "裁剪": ["crop"],
    "裁切": ["crop"],
    "帧": ["frames", "frame"],
    "抽帧": ["frames", "frame"],
    "预览": ["preview"],
    "总结": ["summary", "notes"],
    "摘要": ["summary"],
    "快速": ["fast"],
    "填充": ["fill"],
    "显卡": ["gpu"],
    "缺失": ["miss"],
    "丢失": ["miss"],
    "热门": ["hot"],
    "质检": ["qa"],
    "状态": ["status"],
    "元数据": ["meta"],
    "保留": ["keep"],
    "已修复": ["fixed"],
    # ↓ 日常口语补充(数据驱动:对齐语料真实 token out/fixed/final/segment/combine…)
    "修好": ["fixed", "repaired", "out"],
    "成品": ["out", "final", "result"],
    "切": ["cut", "split", "clip", "segment"],
    "时间段": ["segment", "clip", "time"],
    "剪辑": ["edit", "cut", "clip"],
    "切片": ["segment", "clip", "slice"],
    "合成": ["combine", "combined"],
    "合并": ["merge", "combine"],
    "水印": ["watermark", "logo", "delogo"],
    "台标": ["logo", "watermark", "delogo"],
    # ↓ 2026-10-06 第四轮实例测试暴露的跨语缺口(数据驱动:对齐语料真实 token)
    "标志": ["logo", "watermark", "delogo"],            # remove the logo → 去台标成品
    "语音转文本": ["subs", "srt", "asr", "transcribe"], # speech to text(无 subtitle 词时)
    "转录": ["subs", "srt", "asr", "transcribe"],
    "精简": ["trim", "cut", "clip", "segment"],         # trim intro/outro → 片段
    "上色": ["colorize", "color", "codeformer", "fixed"], # 中文手写 上色
    "彩色": ["color", "colorize", "codeformer", "fixed"], # grayscale to color(译中:彩色)
    "灰度": ["grayscale", "gray", "colorize", "codeformer", "fixed"],
    # ↓ 2026-10-06 第六轮实例测试(缩写/方言/长句)暴露的缺口(数据驱动)
    "放大": ["upscale", "esrgan", "deblur"],            # esrgan x4 upscale → 去模糊成品
    "动漫": ["anime", "cartoon", "deblur", "old_sttn"], # 老动画太糊了 → deblur/STTN
    "动画": ["anime", "cartoon", "deblur", "old_sttn"],
    "提升": ["upscale", "enhance", "deblur"],          # turn low-res into watchable / 提升至4K
    "低分辨率": ["lowres", "deblur", "upscale"],        # low res
    "低清": ["lowres", "deblur", "upscale"],
    "效果": ["result", "out", "cmp"],
    "对比图": ["cmp", "compare"],
    # 「画面→frame/scene」已删(2026-09-28):泛场景词展开让 name 含 frame 的条目
    # (name 权重 3.0)压过 description 含 lama 的真答案(1.5),Lama 查询 P@5 卡 0.20 根因。
    "背景": ["background", "bg"],
    # ↓ 2026-09-28 由窄查询评估暴露的领域缺口(数据驱动:语料里真实存在的 token)
    "字形": ["glyph"],
    "繁体": ["hant", "zh-hant"],
    "去马赛克": ["demosaic"],
    # 注1:「补全→fill/inpaint」试加过,R@20 0.80→0.20(fill 命名条目稀释),已撤。
    #      Lama 类查询靠查询词自带 lama 字面 token 即可命中。
    # 注2:「画面→frame/scene」已删——泛场景词展开让 name 含 frame 的条目(纯字段名
    #      匹配)压过 description 含 Lama 的真答案(Lama 查询 P@5 0.20 的根因)。
}

# 缩写/简称归一(查询理解层,数据驱动:只收语料真实 token + 明确概念缩写)。
# 与 QUERY_SYNONYMS 分工:后者中文→英文语料同义词;本表专补"英文缩写/中文简称"缺口
# (原 expand_query 对纯英文查询原样返回,4K/语音识别/文字识别 等无法归一)。
# 多语查询由上层 _maybe_translate 译中后再进 expand_query,不在此写死多语表(避免又一张封闭业务表)。
QUERY_ABBREV = {
    # 画质/超分(语料 upscale/esrgan/deblur)
    "4k": ["upscale", "esrgan"], "8k": ["upscale", "esrgan"],
    "超清": ["upscale", "esrgan"], "超分辨率": ["upscale", "esrgan", "super resolution"],
    # 语音/文字识别(语料 asr/ocr/transcribe/subs)
    "语音识别": ["asr", "transcribe", "subs"], "文字识别": ["ocr"],
    # 硬件(语料 gpu)
    "gpu": ["gpu"],
    # 软件界面/帧率(语料 ui/frames/frame)
    "界面": ["ui", "interface"], "帧率": ["fps", "frames", "frame"],
}

# 「泛化词」:命中面太宽,只在查询里没有更具体概念时才展开。
# 实测边界:只收**媒体类型词**(video/mp4/png/jpg…会匹配几百个文件名,
# 纯稀释);而 对比→cmp/compare、结果→out/final 是**答案型词**(compare10s/final_*
# 正是用户要的),降权它们反而把最佳答案挤出前排(渲染结果对比实测回归),保持强展开。
# 2026-09-28:音频/音轨 也移出 weak——weak 是全有全无抑制,查询里只要有 b站/字幕等
# 强概念,音频→audio/m4a 就永不展开;而 m4a 全库仅 2 条,是高精度答案词(b站音频实测)。
_WEAK_SYNONYMS = {"视频", "图片", "状态"}


_ABBREV_RE = {}


def _abbrev_expand(q):
    """缩写/简称归一:英文缩写按词边界匹配(防 said 误中 ai),中文简称按子串。
    返回需追加词列表(与 QUERY_SYNONYMS 去重后由 expand_query 追加)。"""
    ql = (q or "").lower()
    add = []
    for ab, ens in QUERY_ABBREV.items():
        if ab.isascii():
            pat = _ABBREV_RE.get(ab)
            if pat is None:
                pat = re.compile(r"(?<![a-z0-9])" + re.escape(ab.lower()) + r"(?![a-z0-9])")
                _ABBREV_RE[ab] = pat
            if pat.search(ql):
                add.extend(ens)
        elif ab in q:
            add.extend(ens)
    return add


def expand_query(q):
    """中文问句/英文缩写 → 追加语料英文对应词(只加词不改词,原有命中只会更靠前)。
    两层归一:① 缩写/简称(QUERY_ABBREV,词边界,补 4K/语音识别/文字识别 等原"纯英文原样
    返回"缺口);② 中文同义词(QUERY_SYNONYMS)。多语查询由上层 _maybe_translate 译中后再进本函数。

    泛化词(_WEAK_SYNONYMS,如 对比/视频/图片)只在查询里**没有更具体概念**时才展开:
    「显卡对比」→ 只加 gpu;单独问「视频」→ 仍展开 video/mp4。"""
    if not q:
        return q
    strong, weak = [], []
    for zh, ens in QUERY_SYNONYMS.items():
        if zh in q:
            (weak if zh in _WEAK_SYNONYMS else strong).extend(ens)
    extra = strong or weak
    add = _abbrev_expand(q) + list(extra)
    if not add:
        return q
    seen, out = set(), []
    for w in add:
        if w not in seen:
            seen.add(w)
            out.append(w)
    return q + " " + " ".join(out)


def distinct_tags():
    """返回 [(tag, count), ...],按出现次数倒序。用于面板的标签筛选器。"""
    con = _con()
    con.row_factory = sqlite3.Row
    rows = con.execute("SELECT tags FROM materials").fetchall()
    con.close()
    cnt = {}
    for r in rows:
        for t in (r["tags"] or "").split(","):
            t = t.strip()
            if t:
                cnt[t] = cnt.get(t, 0) + 1
    return sorted(cnt.items(), key=lambda x: -x[1])


def duplicates():
    con = _con()
    con.row_factory = sqlite3.Row
    rows = con.execute(
        "SELECT sha256, COUNT(*) c, GROUP_CONCAT(id) ids FROM materials GROUP BY sha256 HAVING c>1"
    ).fetchall()
    con.close()
    return [dict(r) for r in rows]


def update_tags(mid, tags, purge_ai_tags=True):
    """更新素材的权威标签列(tags)。**整体替换**语义(调用方需自备合并结果)。

    Agent/MCP 打标请用 ``merge_material_tags``(只增不删 + 系统面标签护栏)。

    默认 purge_ai_tags=True:同步清理 ai_tags 中不在新 tags 里的 token。ai_tags 是
    LLM 自动打标产物,常含幻觉(实测 qwen2.5:7b 给烹饪视频打 subs/codeformer),
    使「删除幻觉标签」目标真正落地(agent 与 MCP 的 update_tags 共用本逻辑)。
    返回 {"ok","id","tags","ai_tags_kept","ai_tags_removed"} 供调用方回显。
    """
    m = get_material(mid)
    old = (m or {}).get("tags", "")
    # 2026-11-10:tags 与 purge 后的 ai_tags 在**同一事务**里一次写入,
    # 并由 `_versioned_update` 留写前快照(旧版两次独立 UPDATE,原子性/版本都不完整)。
    fields = {"tags": tags}
    kept, removed = [], []
    if purge_ai_tags and m:
        ai = [t.strip() for t in (m.get("ai_tags") or "").split(",") if t.strip()]
        want = set(t.strip() for t in tags.split(",") if t.strip())
        for t in ai:
            (kept if t in want else removed).append(t)
        if removed:
            fields["ai_tags"] = ",".join(kept)
    r = _versioned_update(mid, fields, actor="app", action="update_tags",
                          log_action="update_tags",
                          detail=f"tags: {old!r} -> {tags!r}")
    _sync_material_vector(mid)          # 向量失效闭环:tags 是 doc_text 组成部分
    return {"ok": r["ok"], "id": mid, "tags": tags,
            "ai_tags_kept": kept, "ai_tags_removed": removed,
            "version_id": r["version_id"]}


# 系统面标签(方案 A / bridge):Agent 合并打标时永不可删。
# E2E 教训:7B 只传「美食,料理」做整体替换 → job:/role: 被抹掉,体检与关系链断裂。
_SYSTEM_TAG_EXACT = frozenset({
    "sp", "demux", "asr", "bilibili", "youtube", "upload",
})
_SYSTEM_TAG_PREFIXES = (
    "role:", "has_audio:", "parent:", "from:", "t_start:", "t_end:",
    "job:", "type:", "lang:",
)


def is_system_facet_tag(tag):
    """是否系统/DAM 面标签(合并护栏保护对象)。"""
    t = (tag or "").strip()
    if not t:
        return False
    if t in _SYSTEM_TAG_EXACT:
        return True
    return any(t.startswith(p) for p in _SYSTEM_TAG_PREFIXES)


# ---------- 标签人读文案(面板 / 卡片;过滤值仍用原始 tag) ----------
# 与 README 受控词表对齐:系统面给中文名,内容标签原样展示。
_TAG_EXACT_LABEL_ZH = {
    "sp": "来源·流水线",
    "upload": "来源·上传",
    "bilibili": "平台·B站",
    "youtube": "平台·YouTube",
    "demux": "拆条产物",
    "asr": "ASR 音轨",
}
_TAG_EXACT_LABEL_EN = {
    "sp": "src·pipeline",
    "upload": "src·upload",
    "bilibili": "platform·Bilibili",
    "youtube": "platform·YouTube",
    "demux": "demuxed",
    "asr": "ASR audio",
}
_TAG_TYPE_LABEL_ZH = {
    "media": "源片",
    "clip": "物理切片",
    "subs": "字幕",
    "notes": "笔记",
    "benchmark": "基准样例",
    "render": "渲染预览",
    "test": "测试样例",
    "batch": "任务杂项",  # 旧值,新入库不再写
    "other": "其它",
}
_TAG_TYPE_LABEL_EN = {
    "media": "source media",
    "clip": "export clip",
    "subs": "captions",
    "notes": "notes",
    "benchmark": "benchmark",
    "render": "render",
    "test": "test",
    "batch": "job misc",
    "other": "other",
}
_TAG_ROLE_LABEL_ZH = {
    "master": "母版",
    "clip": "物理切片",
    "silent-picture": "无声画面",
    "audio-stem": "音轨组件",
    "picture": "画面轨",
}
_TAG_ROLE_LABEL_EN = {
    "master": "master",
    "clip": "export clip",
    "silent-picture": "silent picture",
    "audio-stem": "audio stem",
    "picture": "picture track",
}
# 侧栏默认隐藏:与 parent: 同义的旧 from:;时间码噪音;与 kind/role:master 重复的面
_UI_HIDE_TAG_EXACT = frozenset({
    "has_audio:0", "has_audio:1", "role:picture",
})
_UI_HIDE_TAG_PREFIXES = ("from:", "t_start:", "t_end:")


def tag_ui_meta(tag, lang="zh"):
    """单标签面板元数据:{tag,label,group,hint,hide}。lang=zh|en。"""
    t = (tag or "").strip()
    zh = (lang or "zh").lower().startswith("zh")
    exact = _TAG_EXACT_LABEL_ZH if zh else _TAG_EXACT_LABEL_EN
    types = _TAG_TYPE_LABEL_ZH if zh else _TAG_TYPE_LABEL_EN
    roles = _TAG_ROLE_LABEL_ZH if zh else _TAG_ROLE_LABEL_EN
    hide = t in _UI_HIDE_TAG_EXACT or any(t.startswith(p) for p in _UI_HIDE_TAG_PREFIXES)
    group, label, hint = "content", t, t
    if t in exact:
        group, label = "source", exact[t]
        hint = t
    elif t.startswith("type:"):
        v = t[5:]
        group = "type"
        label = (("类型·" if zh else "type·") + types.get(v, v))
        hint = t
    elif t.startswith("role:"):
        v = t[5:]
        group = "role"
        label = (("角色·" if zh else "role·") + roles.get(v, v))
        hint = t
    elif t.startswith("job:"):
        v = t[4:]
        short = v if len(v) <= 10 else (v[:8] + "…")
        group = "job"
        label = (("任务·" if zh else "job·") + short)
        hint = t
    elif t.startswith("album:"):
        # 用户策展合集(内容标签,非系统面):可批量加入/移出,与流水线 job: 并存不互斥。
        v = t[6:] or ("未命名" if zh else "untitled")
        short = v if len(v) <= 16 else (v[:14] + "…")
        group = "album"
        label = (("合集·" if zh else "album·") + short)
        hint = t
    elif t.startswith("parent:"):
        v = t[7:]
        short = v if len(v) <= 10 else (v[:8] + "…")
        group = "rel"
        label = (("父素材·" if zh else "parent·") + short)
        hint = t
    elif t.startswith("lang:"):
        group = "lang"
        label = (("语言·" if zh else "lang·") + t[5:])
        hint = t
    elif t.startswith("has_audio:"):
        group = "tech"
        label = ("有声" if t.endswith(":1") else "无声") if zh else t
        hint = t
    return {"tag": t, "label": label, "group": group, "hint": hint, "hide": hide}


def scrub_deprecated_from_tags(*, limit=0):
    """去掉与 parent: 重复的旧 from: 别名(库内治理,不经 Agent remove 护栏)。"""
    scanned = cleaned = 0
    for m in all_materials():
        if limit and scanned >= limit:
            break
        scanned += 1
        parts = [t.strip() for t in (m.get("tags") or "").split(",") if t.strip()]
        parents = {t[7:] for t in parts if t.startswith("parent:")}
        if not parents:
            continue
        new_parts = [
            t for t in parts
            if not (t.startswith("from:") and t[5:] in parents)
        ]
        if new_parts == parts:
            continue
        _update_material(m["id"], tags=",".join(new_parts))
        cleaned += 1
    return {"scanned": scanned, "cleaned": cleaned}


def tags_for_ui(*, limit=48, lang="zh"):
    """面板标签云:带人读 label,隐藏冗余系统面,按 count 倒序。

    用户 album: 合集(含空合集登记册)始终附带,不受 limit 截断——侧栏「我的合集」依赖这份列表。
    """
    out = []
    seen = set()
    for t, c in distinct_tags():
        meta = tag_ui_meta(t, lang=lang)
        if meta["hide"]:
            continue
        out.append({
            "tag": t, "count": c,
            "label": meta["label"], "group": meta["group"], "hint": meta["hint"],
        })
        seen.add(t)
        if limit and len(out) >= limit:
            break
    # 空合集也要出现:登记册 ∪ 已有 album: 计数覆盖
    for a in listed_albums():
        t = a["tag"]
        if t in seen:
            # 已在词云里的用真实 count 覆盖(listed 可能更新更准)
            for row in out:
                if row["tag"] == t:
                    row["count"] = a["count"]
                    break
            continue
        meta = tag_ui_meta(t, lang=lang)
        out.append({
            "tag": t, "count": a["count"],
            "label": meta["label"], "group": meta["group"], "hint": meta["hint"],
        })
        seen.add(t)
    return out


def _normalize_tag_list(tags):
    if tags is None:
        return []
    if isinstance(tags, (list, tuple, set)):
        return [str(t).strip() for t in tags if str(t).strip()]
    return [t.strip() for t in str(tags).split(",") if t.strip()]


def merge_material_tags(mid, tags="", remove=None, *, purge_ai_tags=True):
    """合并打标:保留已有 → 追加 tags → 仅 remove 可删,且**系统面标签永不删**。

    返回 update_tags 字段 + merged / protected_skipped / removed_applied。
    """
    m = get_material(mid)
    if not m:
        return {"ok": False, "error": "not found: " + str(mid)}
    cur = [t.strip() for t in (m.get("tags") or "").split(",") if t.strip()]
    add = _normalize_tag_list(tags)
    want_remove = set(_normalize_tag_list(remove))
    protected_skipped = sorted(t for t in want_remove if is_system_facet_tag(t))
    removable = {t for t in want_remove if not is_system_facet_tag(t)}
    merged = [t for t in cur if t not in removable]
    for t in add:
        if t and t not in merged:
            merged.append(t)
    new_csv = ",".join(merged)
    r = update_tags(mid, new_csv, purge_ai_tags=purge_ai_tags)
    r["merged"] = new_csv != (m.get("tags") or "")
    r["protected_skipped"] = protected_skipped
    r["removed_applied"] = sorted(removable & set(cur))
    return r


def update_description(mid, desc):
    old = (get_material(mid) or {}).get("description", "")
    r = _versioned_update(mid, {"description": desc}, actor="app",
                          action="update_description",
                          log_action="update_description",
                          detail=f"desc: {old!r} -> {desc!r}")
    _sync_material_vector(mid)      # 向量失效闭环:description 是 doc_text 组成部分
    return r


def set_material_classify(mid, form=None, topics=None, usage=None):
    """批量「移动」用:只改结构化分类列 form/topics/usage,绝不碰 tags。

    None = 不改该字段;传空串可清空。返回 {ok,id,...}。
    """
    m = get_material(mid)
    if not m:
        return {"ok": False, "error": "not found: " + str(mid)}
    fields = {}
    if form is not None:
        fields["form"] = str(form or "").strip()
    if topics is not None:
        if isinstance(topics, (list, tuple)):
            fields["topics"] = ",".join(str(x).strip() for x in topics if str(x).strip())
        else:
            fields["topics"] = str(topics or "").strip()
    if usage is not None:
        if isinstance(usage, (list, tuple)):
            fields["usage"] = ",".join(str(x).strip() for x in usage if str(x).strip())
        else:
            fields["usage"] = str(usage or "").strip()
    if not fields:
        return {"ok": True, "id": mid, "unchanged": True}
    r = _versioned_update(mid, fields, actor="app", action="set_classify",
                          log_action="set_classify", detail=str(fields))
    return {"ok": bool(r.get("ok")), "id": mid, **fields}


def _normalize_coll_tag(tag):
    t = (tag or "").strip()
    if t.startswith("album:") or t.startswith("job:"):
        return t
    return ""


# 空合集登记(尚无成员时也要出现在「我的合集」列表)。文件可重建、可删。
_ALBUM_REG = os.path.join(HUB, "index", "albums.json")


def _load_album_registry():
    try:
        with open(_ALBUM_REG, encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, list):
            return [str(x).strip() for x in data if str(x).strip().startswith("album:")]
    except (OSError, ValueError, TypeError):
        pass
    return []


def _save_album_registry(tags):
    os.makedirs(os.path.dirname(_ALBUM_REG), exist_ok=True)
    uniq, seen = [], set()
    for t in tags:
        t = (t or "").strip()
        if t.startswith("album:") and t not in seen:
            seen.add(t)
            uniq.append(t)
    with open(_ALBUM_REG, "w", encoding="utf-8") as f:
        json.dump(uniq, f, ensure_ascii=False, indent=2)
    return uniq


def register_album(tag):
    """登记用户合集(可空)。返回规范化 album: 标签。"""
    t = _normalize_coll_tag(tag)
    if not t.startswith("album:"):
        return ""
    cur = _load_album_registry()
    if t not in cur:
        cur.append(t)
        _save_album_registry(cur)
    return t


def unregister_album(tag):
    t = _normalize_coll_tag(tag)
    if not t.startswith("album:"):
        return False
    cur = _load_album_registry()
    if t not in cur:
        return False
    _save_album_registry([x for x in cur if x != t])
    return True


def listed_albums():
    """侧栏合集 = 登记册 ∪ 素材上已有的 album: 标签。"""
    found = {}
    for t in _load_album_registry():
        found[t] = 0
    for m in all_materials():
        for x in (m.get("tags") or "").split(","):
            x = x.strip()
            if x.startswith("album:"):
                found[x] = found.get(x, 0) + 1
    return [{"tag": t, "count": n, "title": t[6:] or t} for t, n in sorted(found.items())]


def materials_with_tag(tag):
    """含指定完整 tag 的素材(精确匹配 CSV 项)。"""
    want = (tag or "").strip()
    if not want:
        return []
    out = []
    for m in all_materials():
        tags = [x.strip() for x in (m.get("tags") or "").split(",") if x.strip()]
        if want in tags:
            out.append(m)
    return out


def leave_collection(mid, coll_tag):
    """从合集移出单条:去掉 album:/job: 标签,不删文件。job: 需绕过系统面删护栏。"""
    coll = _normalize_coll_tag(coll_tag)
    if not coll:
        return {"ok": False, "error": "invalid collection tag"}
    m = get_material(mid)
    if not m:
        return {"ok": False, "error": "not found: " + str(mid)}
    cur = [t.strip() for t in (m.get("tags") or "").split(",") if t.strip()]
    if coll not in cur:
        return {"ok": True, "id": mid, "unchanged": True}
    if coll.startswith("album:"):
        return merge_material_tags(mid, remove=coll)
    # job: 系统面不可经 merge 删除 → 直接改写
    new = [t for t in cur if t != coll]
    r = update_tags(mid, ",".join(new), purge_ai_tags=False)
    return {"ok": bool(r.get("ok")), "id": mid, "tags": ",".join(new)}


def rename_album(old_tag, new_tag):
    """重命名用户合集 album:旧 → album:新。只改标签,不碰文件。job: 禁止改名。"""
    old = _normalize_coll_tag(old_tag)
    new = _normalize_coll_tag(new_tag)
    if not old.startswith("album:") or not new.startswith("album:"):
        return {"ok": False, "error": "rename only supports album:"}
    if old == new:
        return {"ok": True, "from": old, "to": new, "done": 0, "unchanged": True}
    rows = materials_with_tag(old)
    done, errors = 0, []
    for m in rows:
        cur = [t.strip() for t in (m.get("tags") or "").split(",") if t.strip()]
        nxt = []
        for t in cur:
            if t == old:
                if new not in nxt:
                    nxt.append(new)
            elif t not in nxt:
                nxt.append(t)
        if nxt == cur:
            continue
        r = update_tags(m["id"], ",".join(nxt), purge_ai_tags=False)
        if r.get("ok"):
            done += 1
        else:
            errors.append({"id": m["id"], "error": r.get("error") or "update failed"})
    # 登记册同步:空合集也能改名后继续出现在侧栏
    if not errors:
        unregister_album(old)
        register_album(new)
    return {
        "ok": done > 0 or not rows or not errors,
        "from": old, "to": new,
        "done": done, "total": len(rows),
        "errors": errors[:20],
    }


def dissolve_collection(coll_tag):
    """解散合集:从全部成员去掉 album:/job: 标签,**绝不删素材文件**。"""
    coll = _normalize_coll_tag(coll_tag)
    if not coll:
        return {"ok": False, "error": "invalid collection tag"}
    rows = materials_with_tag(coll)
    done, errors = 0, []
    for m in rows:
        r = leave_collection(m["id"], coll)
        if r.get("ok"):
            if not r.get("unchanged"):
                done += 1
        else:
            errors.append({"id": m["id"], "error": r.get("error") or "leave failed"})
    if coll.startswith("album:") and not errors:
        unregister_album(coll)
    return {
        "ok": not errors,
        "tag": coll,
        "done": done,
        "total": len(rows),
        "errors": errors[:20],
    }


def _purge_material_derived(mid):
    """素材删除后的派生数据级联清理(最佳实践:主记录删除必须联动向量索引失效)。

    覆盖:三张向量表(embeddings/image_embeddings/clip_frame_embeddings)、
    OCR/视觉/镜头/phash/tech/autotag sidecar、run/understand 记录、缩略图及其
    .fail 失败标记、进程内文本缓存。
    否则 embed_status 覆盖率虚高、孤儿 sidecar 随删除累积。全部尽力而为不抛错。
    2026-10-15:补 autotag_sidecar_path/run_record_path/understand_record_path——
    此前漏清导致删 127 条流水线素材后 index/autotags 残留 24 个孤儿 sidecar。"""
    try:
        con = _con()
        for tbl in ("embeddings", "image_embeddings", "clip_frame_embeddings"):
            try:
                con.execute(f"DELETE FROM {tbl} WHERE mid=?", (mid,))
            except Exception:
                pass
        con.commit()
        con.close()
    except Exception:
        pass
    files = []
    for mk in (visual_sidecar_path, ocr_sidecar_path, asr_sidecar_path, shot_index_path,
               phash_path, tech_path, thumb_path, autotag_sidecar_path,
               run_record_path, understand_record_path):
        try:
            p = mk(mid)
            if p:
                files.append(p)
        except Exception:
            pass
    files.append(os.path.join(THUMBS, mid + ".jpg.fail"))
    for p in files:
        try:
            if p and os.path.isfile(p):
                os.remove(p)
        except OSError:
            pass
    try:
        _VISUAL_TEXT_CACHE.pop(mid, None)
        _ASR_TEXT_CACHE.pop(mid, None)
        _OCR_TEXT_CACHE.pop(mid, None)
    except Exception:
        pass


# 派生数据目录 + 向量表(用于孤儿扫描/清理)
# 注意:必须用函数动态取当前目录——INDEX_DIR 可经测试/运行时重定向,
# 若用导入期快照元组,重定向后扫描会落到旧路径(探针/清理失效)。
_VECTOR_TABLES = ("embeddings", "image_embeddings", "clip_frame_embeddings")


def _derived_targets():
    return [
        (OCR_DIR, ".txt"), (VISUAL_DIR, ".txt"), (ASR_DIR, ".txt"),
        (SHOT_DIR, ".json"), (PHASH_DIR, ".json"), (TECH_DIR, ".json"),
        (AUTOTAG_DIR, ".json"), (RUN_DIR, ".json"), (UNDERSTAND_DIR, ".json"),
        (THUMBS, ".jpg"),
    ]


def count_orphan_derived():
    """统计孤儿派生数据:sidecar/向量属于已删除素材(最佳实践:主记录删除须级联失效)。"""
    mats = {m["id"] for m in all_materials()}
    n = 0
    for d, ext in _derived_targets():
        if not os.path.isdir(d):
            continue
        for fn in os.listdir(d):
            if fn.endswith(ext) and fn[:-len(ext)] not in mats:
                n += 1
    con = _con()
    try:
        for tbl in _VECTOR_TABLES:
            try:
                for (mid,) in con.execute(f"SELECT mid FROM {tbl}"):
                    if mid not in mats:
                        n += 1
            except Exception:
                pass
    finally:
        con.close()
    return n


def purge_orphan_derived(dry_run=False):
    """清理孤儿派生数据(删除素材后遗留的 sidecar/向量)。默认 dry_run=True 只看不删。"""
    mats = {m["id"] for m in all_materials()}
    removed = 0
    for d, ext in _derived_targets():
        if not os.path.isdir(d):
            continue
        for fn in os.listdir(d):
            if not fn.endswith(ext):
                continue
            mid = fn[:-len(ext)]
            if mid not in mats:
                p = os.path.join(d, fn)
                if not dry_run and os.path.isfile(p):
                    try:
                        os.remove(p)
                    except OSError:
                        pass
                removed += 1
    con = _con()
    try:
        for tbl in _VECTOR_TABLES:
            try:
                ids = [mid for (mid,) in con.execute(f"SELECT mid FROM {tbl}") if mid not in mats]
                if ids and not dry_run:
                    con.executemany(f"DELETE FROM {tbl} WHERE mid=?", [(i,) for i in ids])
                    con.commit()
                removed += len(ids)
            except Exception:
                pass
    finally:
        con.close()
    return removed


def remove_material(mid):
    m = get_material(mid)
    if m:
        # 外部引用(跨项目联动)只删索引,不动原文件
        if m.get("location") != "external":
            p = m["rel_path"]
            if not os.path.isabs(p):
                p = os.path.join(HUB, p)
            if os.path.exists(p):
                os.makedirs(TRASH, exist_ok=True)
                shutil.move(p, os.path.join(TRASH, os.path.basename(p)))
    con = _con()
    con.execute("DELETE FROM materials WHERE id=?", (mid,))
    con.commit()
    con.close()
    bump_generation()               # 素材集合变化 → 统计/检索缓存即时失效
    _purge_material_derived(mid)    # 向量/sidecar/缩略图级联清理,不留孤儿
    mm = m or {}
    log_history("app", "remove", mid,
                f"removed: {mm.get('name', '')} (location={mm.get('location', '')})")


# ---------- 采集 / 整理 ----------
def _unique_dest(dest_dir, name):
    dest = os.path.join(dest_dir, name)
    if not os.path.exists(dest):
        return dest
    base, ext = os.path.splitext(name)
    i = 1
    while os.path.exists(dest):
        dest = os.path.join(dest_dir, f"{base}-{i}{ext}")
        i += 1
    return dest


_BLOCKED_UPLOAD_EXT = frozenset(
    (".exe", ".dll", ".bat", ".cmd", ".msi", ".scr", ".com", ".ps1", ".vbs", ".sh")
)


def ingest_file(src, move=True, source="", form="", topics="", usage=""):
    """整理单个文件:去重(按 sha256)、分类、命名规范、入索引。
    返回 {status:'added'|'duplicate'|'rejected', id, path?}。
    - 可执行/脚本扩展名拒收(DAM 不是软件仓库;超限大文件走链接引用或 CLI);
      拒收件同样移入 TRASH,不残留 ingest 目录。
    - source 非空时同时落为来源标签(如 upload,面板可筛「来源·上传」)。"""
    if not os.path.exists(src):
        return None
    ext = os.path.splitext(src)[1].lower()
    if ext in _BLOCKED_UPLOAD_EXT:
        if move:
            os.makedirs(TRASH, exist_ok=True)
            shutil.move(src, _unique_dest(TRASH, os.path.basename(src)))
        return {"status": "rejected", "reason": "blocked_ext", "ext": ext}
    sha = compute_sha256(src)
    con = _con()
    ex = con.execute("SELECT id FROM materials WHERE sha256=?", (sha,)).fetchone()
    con.close()
    if ex:
        if move:
            os.makedirs(TRASH, exist_ok=True)
            shutil.move(src, _unique_dest(TRASH, os.path.basename(src)))
        return {"status": "duplicate", "id": ex[0]}
    kind = classify(src)
    name = sanitize_name(os.path.basename(src))
    dest = _unique_dest(os.path.join(MATERIALS, kind), name)
    # 目标类别目录可能不存在(全新安装 / 首次入库新类别):实测缺它会 FileNotFoundError
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    if move:
        shutil.move(src, dest)
    else:
        shutil.copy2(src, dest)
    mid = sha[:12]
    tags = _merge_tag_csv("", media_facet_tags(dest if os.path.isfile(dest) else src, kind))
    if source:
        tags = _merge_tag_csv(tags, [source])
    add_material(
        id=mid, kind=kind, ext=os.path.splitext(name)[1].lower(), name=name,
        rel_path=os.path.relpath(dest, HUB), size=os.path.getsize(dest), sha256=sha,
        tags=tags, description="", source=source, orig_name=os.path.basename(src),
        created_at=datetime.datetime.now().isoformat(timespec="seconds"),
        form=form, topics=topics, usage=usage,
    )
    normalize_name(mid)          # 入库即规范化显示名(只改 name,不动 rel_path/磁盘)
    bump_generation()             # 新增素材 → 统计/检索缓存即时失效
    return {"status": "added", "id": mid, "path": os.path.relpath(dest, HUB)}


def _material_abs_path(m):
    p = m.get("external_path") or ""
    if m.get("location") == "external" and p:
        return p
    rp = m.get("rel_path") or ""
    if not rp:
        return ""
    return rp if os.path.isabs(rp) else os.path.join(HUB, rp)


def split_video_to_silent_and_audio(mid, *, force=False):
    """把库里一条有声视频拆成：无声画面(silent) + 音轨(audio)。

    原 videos 条目保留。无声 = 无 audio stream 的 mp4（-an / -map 0:v）。
    物理 clip(role:clip) 默认跳过(切条应在母版上做)。
    返回 {status, silent_id?, audio_id?, silent_path?, audio_path?, reason?}。
    """
    m = get_material(mid)
    if not m:
        return {"status": "error", "reason": "not_found"}
    if m.get("kind") != "videos":
        return {"status": "skipped", "reason": f"kind={m.get('kind')}"}
    if is_role_clip(m) and not force:
        return {"status": "skipped", "reason": "role:clip"}
    src = _material_abs_path(m)
    if not src or not os.path.isfile(src):
        return {"status": "error", "reason": "missing_file"}
    if "role:silent-picture" in _material_tag_set(m) and not force:
        # 已是静音画面组件(现在 kind 仍是 videos)
        return {"status": "skipped", "reason": "already_silent"}
    if not probe_has_audio(src) and not force:
        # 已无音轨：补 has_audio:0 分面即可（kind 仍是 videos，不再单列 silent）
        _update_material(
            mid,
            tags=_merge_tag_csv(m.get("tags"), ["has_audio:0"]),
        )
        return {"status": "reclassified", "id": mid, "kind": "videos"}

    ff = ffmpeg_path()
    if not ff:
        return {"status": "error", "reason": "no_ffmpeg"}
    flags = 0x08000000 if os.name == "nt" else 0
    stem = os.path.splitext(sanitize_name(m.get("name") or os.path.basename(src)))[0]
    silent_dir = os.path.join(MATERIALS, "silent")
    audio_dir = os.path.join(MATERIALS, "audio")
    os.makedirs(silent_dir, exist_ok=True)
    os.makedirs(audio_dir, exist_ok=True)
    silent_path = _unique_dest(silent_dir, f"{stem}_silent.mp4")
    audio_path = _unique_dest(audio_dir, f"{stem}_track.wav")

    try:
        _run_ffmpeg_safe(
            [ff, "-y", "-i", src, "-map", "0:v:0", "-c:v", "copy", "-an", silent_path],
            check=True, capture_output=True, creationflags=flags, timeout=600,
        )
    except Exception as e:
        return {"status": "error", "reason": f"silent_demux:{type(e).__name__}:{e}"}

    audio_ok = False
    if probe_has_audio(src):
        try:
            _run_ffmpeg_safe(
                [
                    ff, "-y", "-i", src, "-vn",
                    "-acodec", "pcm_s16le", "-ar", "48000", "-ac", "2",
                    audio_path,
                ],
                check=True, capture_output=True, creationflags=flags, timeout=600,
            )
            audio_ok = os.path.isfile(audio_path) and os.path.getsize(audio_path) > 0
        except Exception:
            audio_ok = False

    out = {"status": "ok", "source_id": mid}
    # Register silent (already under materials/silent → don't copy again)
    sha_s = compute_sha256(silent_path)
    con = _con()
    ex_s = con.execute("SELECT id FROM materials WHERE sha256=?", (sha_s,)).fetchone()
    con.close()
    if ex_s:
        out["silent_id"] = ex_s[0]
        out["silent_status"] = "duplicate"
    else:
        sid = sha_s[:12]
        add_material(
            id=sid, kind="videos", ext=".mp4",
            name=os.path.basename(silent_path),
            rel_path=os.path.relpath(silent_path, HUB),
            size=os.path.getsize(silent_path), sha256=sha_s,
            tags=_merge_tag_csv(
                "sp,demux," + ",".join(relation_tags(mid) + inherit_parent_context_tags(mid)),
                media_facet_tags(silent_path) + ["role:silent-picture", "has_audio:0"],
            ),
            description=(m.get("description") or "").strip() or f"无声画面 ← {m.get('name')}",
            source="demux-silent", orig_name=os.path.basename(silent_path),
            created_at=datetime.datetime.now().isoformat(timespec="seconds"),
        )
        out["silent_id"] = sid
        out["silent_status"] = "added"
    out["silent_path"] = silent_path

    if audio_ok:
        sha_a = compute_sha256(audio_path)
        con = _con()
        ex_a = con.execute("SELECT id FROM materials WHERE sha256=?", (sha_a,)).fetchone()
        con.close()
        if ex_a:
            out["audio_id"] = ex_a[0]
            out["audio_status"] = "duplicate"
        else:
            aid = sha_a[:12]
            add_material(
                id=aid, kind="audio", ext=".wav",
                name=os.path.basename(audio_path),
                rel_path=os.path.relpath(audio_path, HUB),
                size=os.path.getsize(audio_path), sha256=sha_a,
                tags=_merge_tag_csv(
                    "sp,demux,role:audio-stem,has_audio:1,"
                    + ",".join(relation_tags(mid) + inherit_parent_context_tags(mid)),
                    [],
                ),
                description=f"音轨 ← {m.get('name')}",
                source="demux-audio", orig_name=os.path.basename(audio_path),
                created_at=datetime.datetime.now().isoformat(timespec="seconds"),
            )
            out["audio_id"] = aid
            out["audio_status"] = "added"
        out["audio_path"] = audio_path
    elif os.path.isfile(audio_path):
        try:
            os.remove(audio_path)
        except OSError:
            pass

    # 拆条后给母版补 role:master(幂等)
    cur = get_material(mid)
    if cur and cur.get("kind") == "videos":
        _update_material(
            mid,
            tags=_merge_tag_csv(
                cur.get("tags"),
                ["role:master", "role:picture", "has_audio:1"],
            ),
        )

    return out


def split_all_videos_to_silent(*, force=False, limit=0):
    """对库内全部 videos 拆无声画面 + 音轨(跳过 role:clip)。"""
    ms = [
        m for m in all_materials()
        if m.get("kind") == "videos" and (force or not is_role_clip(m))
    ]
    results = []
    for i, m in enumerate(ms):
        if limit and i >= limit:
            break
        results.append(split_video_to_silent_and_audio(m["id"], force=force))
    return {
        "total": len(ms),
        "ran": len(results),
        "ok": sum(1 for r in results if r.get("status") in ("ok", "reclassified")),
        "results": results,
    }


def ingest_dir(dirpath, source=""):
    results = []
    for root, _, files in os.walk(dirpath):
        for f in files:
            p = os.path.join(root, f)
            if p.endswith(".db"):
                continue
            r = ingest_file(p, move=True, source=source)
            if r:
                results.append(r)
    return results


def ingest_external(src, source="", tags="", description="", kind=None):
    """登记外部文件(不移动/复制),按原路径引用。用于跨项目联动(如 subtitle_pipeline)。

    视频等大文件不进 materials/ 仓库,只在索引里记 external_path,预览时按需读取,
    避免重复占盘。按 sha256 去重;重复时合并 tags(并补空 description)。"""
    src = os.path.abspath(src)
    if not external_path_allowed(src):
        return {"status": "rejected",
                "reason": "external_path outside allowed roots "
                          "(set VITUAL_HUB_EXT_ROOTS to widen)"}
    if not os.path.exists(src) or os.path.isdir(src):
        return None
    base = os.path.basename(src)
    if base.startswith("_probe"):
        return {"status": "skipped", "reason": "probe_stub"}
    sha = compute_sha256(src)
    con = _con()
    con.row_factory = sqlite3.Row
    want_kind = kind or classify(src)
    incoming = [t.strip() for t in (tags or "").split(",") if t.strip()]
    incoming.extend(media_facet_tags(src, want_kind, tags))
    by_path = con.execute(
        "SELECT * FROM materials WHERE location='external' AND external_path=?",
        (src,),
    ).fetchone()
    if by_path:
        mid = by_path["id"]
        merged = _merge_tag_csv(by_path["tags"], incoming)
        # 流水线原地重制同名成品时（无声→带声），互斥的 has_audio 面标签必须替换，
        # 不能只增不删，否则面板会一直挂「静音」。
        probe = next((t for t in incoming if t.startswith("has_audio:")), "")
        if probe:
            merged = reconcile_audio_facets(merged, probe == "has_audio:1")
        fields = {"kind": want_kind, "tags": merged}
        if by_path["sha256"] != sha:
            fields.update({
                "sha256": sha,
                "size": os.path.getsize(src),
                "name": sanitize_name(os.path.basename(src)),
                "ext": os.path.splitext(src)[1].lower(),
                "rel_path": src,
            })
        if description:
            fields["description"] = description
        if source:
            fields["source"] = source
        con.close()
        _update_material(mid, **fields)
        if by_path["sha256"] != sha:
            normalize_name(mid)  # 上面把 name 重置成磁盘名，恢复规范显示名
        return {
            "status": "updated" if by_path["sha256"] != sha else "duplicate",
            "id": mid,
            "merged": True,
        }
    ex = con.execute("SELECT * FROM materials WHERE sha256=?", (sha,)).fetchone()
    if ex:
        mid = ex["id"]
        fields = {}
        merged_tags = _merge_tag_csv(ex["tags"], incoming)
        if merged_tags != (ex["tags"] or ""):
            fields["tags"] = merged_tags
        if (ex["kind"] or "") != want_kind:
            fields["kind"] = want_kind
        if description and not (ex["description"] or "").strip():
            fields["description"] = description
        if source and not (ex["source"] or "").strip():
            fields["source"] = source
        if (ex["external_path"] or "") != src and (ex["location"] or "") == "external":
            fields["external_path"] = src
            fields["rel_path"] = src
        con.close()
        if fields:
            _update_material(mid, **fields)
        return {"status": "duplicate", "id": mid, "merged": bool(fields)}
    name = sanitize_name(os.path.basename(src))
    mid = sha[:12]
    con.execute(
        """INSERT OR REPLACE INTO materials
           (id,kind,ext,name,rel_path,size,sha256,tags,description,source,orig_name,created_at,location,external_path)
           VALUES(:id,:kind,:ext,:name,:rel_path,:size,:sha256,:tags,:description,:source,:orig_name,:created_at,'external',:external_path)""",
        dict(id=mid, kind=want_kind, ext=os.path.splitext(name)[1].lower(), name=name,
             rel_path=src, size=os.path.getsize(src), sha256=sha,
             tags=_merge_tag_csv("", incoming),
             description=description, source=source, orig_name=os.path.basename(src),
             created_at=datetime.datetime.now().isoformat(timespec="seconds"),
             external_path=src),
    )
    con.commit()
    con.close()
    normalize_name(mid)          # 入库即规范化显示名(只改 name,不动 external_path/磁盘)
    # P4：入库即近重复预检（仅提示不阻断；库内无 phash sidecar 时为空，零误报）
    near = near_duplicate_check(src, limit=5)
    return {"status": "added", "id": mid, "near_duplicates": near}


def scan_materials():
    """重新扫描 materials/ 全树,补录索引中缺失的文件(基于 sha256 id)。"""
    results = []
    # 一次性读入已有 id 集合:避免每个文件都新建/关闭 SQLite 连接(大目录 O(N) 连接开销)
    con = _con()
    try:
        existing_ids = {r[0] for r in con.execute("SELECT id FROM materials")}
    finally:
        con.close()
    for kind in list(KINDS) + ["other"]:
        d = os.path.join(MATERIALS, kind)
        if not os.path.isdir(d):
            continue
        for f in os.listdir(d):
            p = os.path.join(d, f)
            if os.path.isfile(p):
                sha = compute_sha256(p)
                mid = sha[:12]
                if mid not in existing_ids:
                    add_material(
                        id=mid, kind=kind, ext=os.path.splitext(f)[1].lower(), name=f,
                        rel_path=os.path.relpath(p, HUB), size=os.path.getsize(p), sha256=sha,
                        tags="", description="", source="scan", orig_name=f,
                        created_at=datetime.datetime.now().isoformat(timespec="seconds"),
                    )
                    normalize_name(mid)      # 入库即规范化显示名
                    results.append(mid)
                    existing_ids.add(mid)     # 同一次扫描内避免重复处理
    return results


# ---------- 命名规范化(见 naming.py) ----------
# 最佳实践:显示名应自解释、唯一、可溯源。铁律是**只改索引里的 name**——
# `orig_name` 保留磁盘真实文件名,`rel_path`/`external_path`/磁盘文件一律不动
# (external 引用改磁盘 = 破坏上游管线)。规范名由 orig_name 推导,故幂等。
def normalize_name(mid, dry_run=False):
    """规范化单条素材的显示名。返回新名(无变化则返回当前名);素材不存在返回 None。"""
    import naming
    m = get_material(mid)
    if not m:
        return None
    src = (m.get("orig_name") or "").strip() or (m.get("name") or "")
    new = naming.canonical_name(src, m.get("kind", ""), m.get("tags", ""), mid=mid,
                                description=m.get("description", ""))
    if new == (m.get("name") or ""):
        return new
    if not dry_run:
        con = _con()
        con.execute(
            "UPDATE materials SET name=?, orig_name=COALESCE(NULLIF(orig_name,''),?) WHERE id=?",
            (new, m.get("name", ""), mid))
        con.commit()
        con.close()
        log_history("app", "rename", mid, "canonical name")
    return new


def normalize_all_names(dry_run=True):
    """批量规范化全部素材显示名,返回 (changed, total)。默认 dry_run=True(只看不改)。"""
    import naming
    ms = all_materials()
    plan = naming.plan_renames(ms)
    changed = [(m, n) for m, n in plan if n != (m.get("name") or "")]
    if not dry_run and changed:
        con = _con()
        for m, n in changed:
            con.execute(
                "UPDATE materials SET name=?, orig_name=COALESCE(NULLIF(orig_name,''),?) WHERE id=?",
                (n, m.get("name", ""), m.get("id")))
        con.commit()
        con.close()
        log_history("app", "rename", "", "canonical names: %d/%d" % (len(changed), len(ms)))
    return len(changed), len(ms)


# ---------- 引用完整性(external 引用巡检) ----------
def broken_externals():
    """列出「失效的外部引用」:source/external 记录指向的原文件已不存在。

    上游项目清理产物、移动目录后常见。索引可随时重建,但先发现才能处理。"""
    out = []
    for m in all_materials():
        if m.get("location") != "external":
            continue
        p = m.get("external_path") or ""
        if not p or not os.path.exists(p):
            out.append(m)
    return out


def prune_broken_externals():
    """删除失效外部引用的索引记录(只删索引,绝不触碰磁盘文件)。返回被清理的记录。"""
    broken = broken_externals()
    for m in broken:
        con = _con()
        con.execute("DELETE FROM materials WHERE id=?", (m["id"],))
        con.commit()
        con.close()
        _purge_material_derived(m["id"])   # 同步清理向量与派生索引,不留孤儿
    return broken


def external_stats(ms=None):
    """外部引用统计:内部素材数 / 外部引用数 / 其中失效数。

    ms 可选:传入已载入的全量列表,避免同一请求内重复全表扫描(/api/stats)。
    """
    ms = all_materials() if ms is None else ms
    ext = [m for m in ms if m.get("location") == "external"]
    bad = [m for m in ext
           if not (m.get("external_path") and os.path.exists(m["external_path"]))]
    return {"internal": len(ms) - len(ext), "external": len(ext), "broken": len(bad)}


def health():
    """健康检查快照:总量、种类分布、重复、引用完整性、封面能力、磁盘占用。"""
    ms = all_materials()
    # 完整 KINDS 分类体系(含 0 计数),与 /api/stats 保持一致
    kinds = {k: 0 for k in list(KINDS) + ["other"]}
    # 内容形式分布:leaf → 一级分组聚合(未归类/无效归 other),与 /api/stats 一致
    forms = {g: 0 for g in FORM_GROUP_LABELS}
    forms["other"] = 0
    topics = {}
    usages = {}
    size = 0
    for m in ms:
        k = m.get("kind") or "other"
        kinds[k] = kinds.get(k, 0) + 1
        g = form_group(m.get("form") or "")
        forms[g] = forms.get(g, 0) + 1
        for t in (m.get("topics") or "").split(","):
            t = t.strip()
            if t:
                topics[t] = topics.get(t, 0) + 1
        for u in (m.get("usage") or "").split(","):
            u = u.strip()
            if u:
                usages[u] = usages.get(u, 0) + 1
        size += m.get("size") or 0
    st = thumbs_status()
    ex = external_stats()
    videos = kinds.get("videos", 0)
    return {
        "ok": (ex["broken"] == 0),
        "total": len(ms),
        "kinds": kinds,
        "forms": forms,
        "topics": topics,
        "usages": usages,
        "bytes": size,
        "duplicates": len(duplicates()),
        "external": ex,
        "thumbs": {**st, "videos": videos, "missing": max(0, videos - st["cached"] - st["failed"])},
        "db": os.path.relpath(INDEX_DB, HUB),
    }


# ---------- 视频封面(缩略图) ----------
# ffmpeg 探测结果缓存,避免每次请求都扫盘。
_FFMPEG_CACHE = {"path": None, "scanned": False}
# 抽帧并发上限:面板一次列出上百个视频时会并发请求封面,限流避免拉起一堆 ffmpeg 进程。
_THUMB_SLOTS = threading.BoundedSemaphore(int(os.environ.get("VITUAL_THUMB_CONCURRENCY", "2")))


def _ffmpeg_candidates():
    """按优先级产出候选 ffmpeg:环境变量 → PATH → 同工作区项目 venv 自带 → 常见安装位。

    很多 Python 包(imageio-ffmpeg / static-ffmpeg / moviepy)会自带 ffmpeg 二进制,
    虽不在 PATH 上,但可直接调用 —— 自动发现即免安装获得抽帧能力。"""
    import glob as _glob
    env = os.environ.get("VITUAL_FFMPEG", "").strip()
    if env:
        yield env
    got = shutil.which("ffmpeg")
    if got:
        yield got
    root = os.path.dirname(HUB)  # 工作区根目录
    patterns = [
        os.path.join(root, "*", ".venv", "Lib", "site-packages", "static_ffmpeg", "bin", "*", "ffmpeg.exe"),
        os.path.join(root, "*", ".venv", "Lib", "site-packages", "imageio_ffmpeg", "binaries", "ffmpeg*.exe"),
        os.path.join(root, "*", "ffmpeg", "bin", "ffmpeg.exe"),
        os.path.join(root, "*", "bin", "ffmpeg.exe"),
        r"C:\ffmpeg\bin\ffmpeg.exe",
        "/usr/local/bin/ffmpeg",
        "/opt/homebrew/bin/ffmpeg",
    ]
    for pat in patterns:
        for hit in sorted(_glob.glob(pat)):
            yield hit


def ffmpeg_path(refresh=False):
    """返回可用的 ffmpeg 可执行文件路径;确实没有则 None。结果缓存。"""
    if refresh or not _FFMPEG_CACHE["scanned"]:
        _FFMPEG_CACHE["scanned"] = True
        _FFMPEG_CACHE["path"] = None
        for c in _ffmpeg_candidates():
            if not c:
                continue
            if os.path.isfile(c):
                _FFMPEG_CACHE["path"] = c
                break
            w = shutil.which(c)
            if w:
                _FFMPEG_CACHE["path"] = w
                break
    return _FFMPEG_CACHE["path"]


def thumb_path(mid):
    return os.path.join(THUMBS, f"{mid}.jpg")


def _abs_source(m):
    """素材的真实磁盘路径(区分内部 / 外部引用)。"""
    if m.get("location") == "external":
        return m.get("external_path") or ""
    p = m["rel_path"]
    return p if os.path.isabs(p) else os.path.join(HUB, p)


# ----------------------------------------------------------------------------
# #9 按需交付(deliver):把素材包 manifest / 指定 id 导出为下游可用变体
# ----------------------------------------------------------------------------
_FMT_MAP = {"mp4": "mp4", "mov": "mov", "webm": "webm", "mkv": "matroska",
            "gif": "gif"}


def _build_deliver_cmd(exe, src, dst, *, fmt="mp4", res="720", clip=None,
                       copy_only=False):
    """拼装 ffmpeg 交付命令(纯参数构造,不执行)。"""
    cmd = [exe, "-v", "error"]
    if clip:
        start, end = float(clip[0]), float(clip[1])
        cmd += ["-ss", "%.3f" % start, "-i", src,
                "-t", "%.3f" % max(0.0, end - start)]
    else:
        cmd += ["-i", src]
    # 编码策略:区间裁剪需重编码;指定分辨率需重编码;否则可选流拷贝(最快)
    if copy_only and clip is None:
        cmd += ["-c", "copy"]
    else:
        cmd += ["-c:v", "libx264", "-preset", "fast", "-c:a", "aac"]
        try:
            rh = int(res)
        except (TypeError, ValueError):
            rh = 0
        if rh > 0:
            cmd += ["-vf", "scale=-2:%d" % rh]
    cmd += ["-f", _FMT_MAP.get(fmt, fmt), dst]
    return cmd


def _deliver_digest(path):
    """交付产物完整性信息 {sha256, bytes}；字段失败为 None（不否掉已成功的交付）。

    供下游核对交付物是否完整/被篡改（P8：交付带校验和）。
    """
    out = {"sha256": None, "bytes": None}
    try:
        out["bytes"] = os.path.getsize(path)
    except OSError:
        pass
    try:
        out["sha256"] = compute_sha256(path)
    except OSError:
        pass
    return out


def deliver_package(manifest_path=None, ids=None, *, out_dir=None,
                    confirm=False, fmt="mp4", res="720",
                    clips=None, copy_only=False, overwrite=False):
    """#9 按需交付:把素材包 manifest 或指定 id 列表导出为下游可用变体。

    安全铁律:只读原素材、只新建交付文件(绝不改动资产本体),落到 out_dir
    (默认 ``index/agent_workspace/deliveries/<时间戳>/``,派生数据,可删可重建)。
    ``confirm=False``(默认)仅返回 dry-run 计划、不写任何文件;``confirm=True``
    才真正调用 ffmpeg 导出。

    Args:
      manifest_path: 素材包 manifest JSON 路径(与 ids 二选一)
      ids: 素材 id 列表(字符串)
      out_dir: 交付目录(默认上述 deliveries 子目录)
      confirm: 是否执行导出(写文件);False=dry-run
      fmt: 目标封装(mp4/mov/webm/mkv/gif)
      res: 目标高度像素(720/1080;0=保持原分辨率)
      clips: 可选区间裁剪 {id: (start, end)}(秒)
      copy_only: True=流拷贝不重编码(仅 remux;res 忽略;clip 仍走重编码)
      overwrite: 目标已存在是否覆盖(否则跳过并标 skipped)

    交付策略按 kind 分流:**视频类**(videos)走 ffmpeg 转码/裁剪;
    **非视频类**(docs/audio/images/project/vector/font 等)按原样复制、保留原扩展名,不做转码
    (实例教训:对 .srt/.ass 硬转 mp4 必然失败)。
    Returns: dict(dry_run, out_dir, plan[], written[], skipped[], errors[])
    """
    target_ids = []
    if manifest_path:
        try:
            with open(manifest_path, encoding="utf-8") as f:
                man = json.load(f)
            for a in (man.get("assets") or []):
                i = a.get("id")
                if i and str(i) not in target_ids:
                    target_ids.append(str(i))
        except Exception as e:  # noqa: BLE001
            return {"error": "manifest read failed: %s" % e,
                    "dry_run": not confirm, "out_dir": out_dir or "",
                    "plan": [], "written": [], "skipped": [], "errors": []}
    for i in (ids or []):
        s = str(i).strip()
        if s and s not in target_ids:
            target_ids.append(s)

    if not target_ids:
        return {"error": "no target ids (provide manifest_path or ids)",
                "dry_run": not confirm, "out_dir": out_dir or "",
                "plan": [], "written": [], "skipped": [], "errors": []}

    exe = ffmpeg_path()
    if out_dir:
        out_dir = os.path.abspath(out_dir)
    else:
        out_dir = os.path.join(HUB, "index", "agent_workspace",
                               "deliveries", time.strftime("%Y%m%d_%H%M%S"))

    plan, written, skipped, errors = [], [], [], []
    for mid in target_ids:
        m = get_material(mid)
        if not m:
            errors.append({"id": mid, "status": "not_found"})
            plan.append({"id": mid, "status": "not_found"})
            continue
        src = _abs_source(m)
        if not src or not os.path.exists(src):
            errors.append({"id": mid, "status": "source_missing", "src": src})
            plan.append({"id": mid, "status": "source_missing", "src": src})
            continue
        clip = (clips or {}).get(mid)
        nm = re.sub(r"\W+", "_", (m.get("name") or mid))[:40].strip("_") or mid
        # 非视频类(文档/字幕/音频/图片)不强行转码:按原样复制交付并保留原扩展名。
        # 实例教训:对 .srt/.ass 硬转 mp4 必然失败(ffmpeg 无法把字幕当视频编码)。
        video_like = m.get("kind") in VIDEO_LIKE_KINDS
        if video_like:
            dst = os.path.join(out_dir, "%s_%s.%s" % (mid, nm, fmt))
            cmd = _build_deliver_cmd(exe, src, dst, fmt=fmt, res=res,
                                     clip=clip, copy_only=copy_only)
        else:
            ext = os.path.splitext(src)[1].lstrip(".") or "bin"
            dst = os.path.join(out_dir, "%s_%s.%s" % (mid, nm, ext))
            cmd = ["copy", src, dst]
        entry = {"id": mid, "src": src, "dst": dst, "cmd": cmd,
                 "clip": list(clip) if clip else None,
                 "mode": "transcode" if video_like else "copy",
                 "status": "planned"}
        plan.append(entry)
        if not confirm:
            continue
        if os.path.exists(dst) and not overwrite:
            skipped.append({"id": mid, "dst": dst, "status": "exists",
                            **_deliver_digest(dst)})
            entry["status"] = "skipped_exists"
            continue
        os.makedirs(out_dir, exist_ok=True)
        if not video_like:
            try:
                shutil.copy2(src, dst)
                written.append({"id": mid, "dst": dst, "status": "copied",
                                **_deliver_digest(dst)})
                entry["status"] = "copied"
            except Exception as e:  # noqa: BLE001
                errors.append({"id": mid, "status": "copy_error",
                               "detail": str(e)[:200]})
                entry["status"] = "copy_error"
            continue
        if exe is None:
            errors.append({"id": mid, "status": "no_ffmpeg"})
            entry["status"] = "no_ffmpeg"
            continue
        flags = 0x08000000 if os.name == "nt" else 0
        try:
            p = _run_ffmpeg_safe(cmd, stdout=subprocess.DEVNULL,
                               stderr=subprocess.PIPE, timeout=600,
                               creationflags=flags)
            if p.returncode == 0 and os.path.exists(dst) and os.path.getsize(dst) > 0:
                written.append({"id": mid, "dst": dst, "status": "ok",
                                **_deliver_digest(dst)})
                entry["status"] = "ok"
            else:
                err = (p.stderr or b"").decode("utf-8", "ignore")[:300]
                errors.append({"id": mid, "status": "ffmpeg_error", "detail": err})
                entry["status"] = "ffmpeg_error"
        except Exception as e:  # noqa: BLE001
            errors.append({"id": mid, "status": "exception", "detail": str(e)[:200]})
            entry["status"] = "exception"

    return {"dry_run": not confirm, "out_dir": out_dir, "plan": plan,
            "written": written, "skipped": skipped, "errors": errors}


def _make_thumb_pil(m, dst):
    """图片/动画(GIF)用 PIL 重采样成缩略图 jpg。

    不碰 ffmpeg,规避其特殊字符路径坑(此前视频抽帧在此栽过);PIL 直接用系统
    open 读 UTF-8 路径,中文/空格素材安全。动画只取首帧作静态封面。"""
    src = _abs_source(m)
    if not src or not os.path.exists(src):
        return None
    os.makedirs(THUMBS, exist_ok=True)
    try:
        from PIL import Image
        with Image.open(src) as im:
            im = im.convert("RGB")  # GIF 调色板/透明 → RGB,统一输出 jpg
            max_side = int(os.environ.get("VITUAL_THUMB_MAX", "512"))
            im.thumbnail((max_side, max_side))
            im.save(dst, "JPEG", quality=82)
    except Exception as e:
        # 解码失败(损坏图)留标记,避免反复重试
        try:
            with open(dst + ".fail", "w", encoding="utf-8") as f:
                f.write("PIL: " + str(e)[:400])
        except OSError:
            pass
        return None
    return dst if (os.path.exists(dst) and os.path.getsize(dst) > 0) else None


def make_thumb(mid, retry_failed=False):
    """为素材生成封面 jpg,缓存到 index/thumbs/<id>.jpg。
    视频/无声:ffmpeg 抽帧;图片/动画:PIL 缩略图;其余(文档/字幕/音频)返回 None。
    返回封面路径;源缺失/抽帧失败均返回 None,并写 `<id>.jpg.fail` 标记防反复重试
    (重试:purge_thumbs() 清标记,或传 retry_failed=True)。"""
    m = get_material(mid)
    if not m:
        return None
    kind = m["kind"]
    dst = thumb_path(mid)
    if os.path.exists(dst) and os.path.getsize(dst) > 0:
        return dst
    if not retry_failed and os.path.exists(dst + ".fail"):
        return None
    # 图片/动画:PIL 重采样(比原图小得多,卡片加载更快;不依赖 ffmpeg)
    if kind == "images":
        return _make_thumb_pil(m, dst)
    if kind not in VIDEO_LIKE_KINDS:
        return None
    # 视频:ffmpeg 抽帧(原逻辑,未改)
    exe = ffmpeg_path()
    if not exe:
        return None
    src = _abs_source(m)
    if not src or not os.path.exists(src):
        return None
    os.makedirs(THUMBS, exist_ok=True)
    # 默认取第 1 秒(避开片头黑帧);环境变量可调,短视频失败时回退到 0 秒。
    seek = os.environ.get("VITUAL_THUMB_SEEK", "1")
    flags = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW,避免弹黑框
    last_err = b""
    with _THUMB_SLOTS:                            # 限流:最多同时抽 2 帧
        if os.path.exists(dst) and os.path.getsize(dst) > 0:
            return dst                            # 等待期间别人已生成
        for ss in (seek, "0"):
            cmd = [exe, "-v", "error", "-y", "-ss", str(ss), "-i", src,
                   "-frames:v", "1", "-vf", "scale=480:-2", "-strict", "unofficial",
                   "-q:v", "4", dst]
            try:
                p = _run_ffmpeg_safe(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                                   timeout=60, creationflags=flags)
                last_err = (p.stderr or b"")[:400]
            except Exception as e:
                last_err = str(e).encode()
                continue
            if os.path.exists(dst) and os.path.getsize(dst) > 0:
                return dst
    # 失败:记录标记(含原因),避免后续每次刷面板都再跑一遍 ffmpeg
    try:
        with open(dst + ".fail", "w", encoding="utf-8") as f:
            f.write(last_err.decode("utf-8", "ignore"))
    except OSError:
        pass
    return None


def thumb_failure_reason(mid):
    """读取失败标记里的 ffmpeg 报错摘要(无标记返回 '')。"""
    p = thumb_path(mid) + ".fail"
    if not os.path.exists(p):
        return ""
    try:
        with open(p, encoding="utf-8", errors="ignore") as f:
            txt = f.read().strip()
    except OSError:
        return "unreadable"
    lines = [l for l in txt.splitlines() if l.strip()]
    return lines[-1][:200] if lines else ""


# ---------- 视频画面 OCR(对齐 §17.2「OCR 入库即可搜」,见最佳实践 §17) ----------
def ocr_sidecar_path(mid):
    """素材的 OCR 文本 sidecar 路径(index/ocr/<id>.txt;派生数据,可随时重建)。"""
    mid = str(mid or "").strip()
    if not mid or any(c in mid for c in "\\/.:"):
        return None                              # 防路径拼接注入
    return os.path.join(OCR_DIR, mid + ".txt")


def ocr_detail_path(mid):
    """OCR 结构化明细 sidecar 路径(index/ocr/<id>.json;bbox+置信,派生可重建)。

    与检索用的 .txt 分离：.txt 仍是纯文本供三路检索；.json 带每行检测框与
    置信度，供下游定位画面文字位置与低置信复核(P3)。
    """
    p = ocr_sidecar_path(mid)
    return (p[:-4] + ".json") if p else None


def asr_sidecar_path(mid):
    """视频/音轨的转写 sidecar(index/asr/<id>.txt)。由同 job 的字幕挂过来,不写 description。"""
    mid = str(mid or "").strip()
    if not mid or any(c in mid for c in "\\/.:"):
        return None
    return os.path.join(ASR_DIR, mid + ".txt")


def visual_sidecar_path(mid):
    """素材的画面描述 sidecar 路径(index/visual/<id>.txt;派生数据,可随时重建)。"""
    mid = str(mid or "").strip()
    if not mid or any(c in mid for c in "\\/.:"):
        return None                              # 防路径拼接注入
    return os.path.join(VISUAL_DIR, mid + ".txt")


def run_record_path(mid):
    """入库链路逐步状态记录(index/run/<id>.json;派生数据,可随时重建)。"""
    mid = str(mid or "").strip()
    if not mid or any(c in mid for c in "\\/.:"):
        return None
    return os.path.join(INDEX_DIR, "run", mid + ".json")


def understand_record_path(mid):
    """结构化理解记录(index/understand/<id>.json;汇总 sidecar,派生可重建)。"""
    mid = str(mid or "").strip()
    if not mid or any(c in mid for c in "\\/.:"):
        return None
    return os.path.join(INDEX_DIR, "understand", mid + ".json")


def normalize_lang_tag(code):
    """把任意语种写法收口到字幕产物的 20 个受控代码(zh-Hant 保留连字符)。

    仅用于 `lang:` 受控词表:模型自由发挥的「中文/Chinese/japanese」一律不认,
    返回 None;只有站点代码或其标准别名才收口成功(见步骤 3)。"""
    raw = (code or "").strip().lower().replace("_", "-")
    if not raw:
        return None
    if raw in SITE_LANG_SET:
        return raw
    if raw in _LANG_ALIASES:
        return _LANG_ALIASES[raw]
    # 站点代码本身带大小写(如 zh-Hant):小写归一后与受控代码小写比较
    for c in SITE_LANGS:
        if c.lower() == raw:
            return c
    return None


_SRT_TIME = re.compile(
    r"(\d{1,2}:\d{2}:\d{2}[,.]\d{1,3})\s*-->\s*(\d{1,2}:\d{2}:\d{2}[,.]\d{1,3})"
)


def srt_cues(text, limit=400):
    """把 srt/vtt 收成带时间的台词行。不要序号和样式标签。"""
    cues = []
    start = end = ""
    buf = []

    def flush():
        line = re.sub(r"<[^>]+>", "", " ".join(buf)).strip()
        line = re.sub(r"\{[^}]*\}", "", line).strip()
        if start and line:
            cues.append(f"[{start}-{end}] {line}")

    for raw in (text or "").splitlines():
        s = raw.strip()
        if not s or s == "WEBVTT":
            continue
        m = _SRT_TIME.search(s)
        if m:
            flush()
            start, end = m.group(1), m.group(2)
            buf = []
            if len(cues) >= limit:
                break
            continue
        if s.isdigit():
            continue
        buf.append(s)
    flush()
    return cues[:limit]


def _subs_prefer_key(m):
    """同一 job 有多语字幕时,优先源语中文,其次英文。不要把全部语种子幕挂上。"""
    path = (m.get("external_path") or m.get("rel_path") or "").replace("\\", "/").lower()
    name = (m.get("name") or "").lower()
    base = os.path.basename(path or name)
    if base == "zh.srt" or name.endswith("_zh.srt"):
        return 0
    if "zh-hant" in base or "zh-hant" in name:
        return 3
    if base == "en.srt" or name.endswith("_en.srt"):
        return 2
    return 5


def attach_job_transcripts(mids=None):
    """把同 job 的一条字幕挂到视频和音轨的 index/asr/<id>.txt。

    不重跑 Whisper:流水线已经产出 .srt。不写 description。
    文本有变化时刷新该条向量。返回 {attached, skipped}。
    """
    ms = all_materials()
    want = set(mids) if mids else None
    subs = [m for m in ms if m.get("kind") == "docs" and "type:subs" in (m.get("tags") or "")]
    by_job = {}
    for s in subs:
        for t in (s.get("tags") or "").split(","):
            t = t.strip()
            if t.startswith("job:"):
                by_job.setdefault(t, []).append(s)
    for job in by_job:
        by_job[job].sort(key=_subs_prefer_key)
    os.makedirs(ASR_DIR, exist_ok=True)
    attached = skipped = 0
    for m in ms:
        if m.get("kind") not in ("videos", "audio"):
            continue
        if want is not None and m["id"] not in want:
            continue
        jobs = [t.strip() for t in (m.get("tags") or "").split(",") if t.strip().startswith("job:")]
        chosen = None
        for job in jobs:
            if by_job.get(job):
                chosen = by_job[job][0]
                break
        if not chosen:
            skipped += 1
            continue
        path = chosen.get("external_path") or ""
        if path and not os.path.isabs(path):
            path = os.path.join(HUB, path)
        if not path or not os.path.isfile(path):
            skipped += 1
            continue
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                body = f.read()
        except OSError:
            skipped += 1
            continue
        cues = srt_cues(body)
        if not cues:
            skipped += 1
            continue
        text = "\n".join(cues)
        dest = asr_sidecar_path(m["id"])
        prev = ""
        if dest and os.path.isfile(dest):
            try:
                with open(dest, "r", encoding="utf-8", errors="ignore") as f:
                    prev = f.read()
            except OSError:
                prev = ""
        if prev == text:
            skipped += 1
            continue
        with open(dest, "w", encoding="utf-8") as f:
            f.write(text)
        _ASR_TEXT_CACHE.pop(m["id"], None)
        _sync_material_vector(m["id"])
        attached += 1
    return {"attached": attached, "skipped": skipped}


# ---------- 同 job 字幕信息(供 run/understand 记录与多语检索) ----------
def _material_job_subs(mid):
    """返回该素材所属 job 的全部字幕素材(按 _subs_prefer_key 排序,源语优先)。"""
    m = get_material(mid)
    if not m:
        return []
    jobs = [t.strip() for t in (m.get("tags") or "").split(",") if t.strip().startswith("job:")]
    if not jobs:
        return []
    subs = [s for s in all_materials() if s.get("kind") == "docs" and "type:subs" in (s.get("tags") or "")]
    out = []
    for s in subs:
        st = s.get("tags") or ""
        if any(t.strip() in jobs for t in st.split(",")):
            out.append(s)
    out.sort(key=_subs_prefer_key)
    return out


def _sub_lang(s):
    """从字幕素材的标签或文件名推测受控语种代码(只认站点 16 语,否则 None)。"""
    for t in (s.get("tags") or "").split(","):
        t = t.strip()
        if t.startswith("lang:"):
            code = normalize_lang_tag(t.split(":", 1)[1])
            if code:
                return code
    base = os.path.basename((s.get("external_path") or s.get("rel_path") or s.get("name") or ""))
    # 长代码优先(zh-Hant 要先于 zh 匹配),且允许语种码位于文件名开头(如 zh.srt)
    for lng in sorted(SITE_LANGS, key=len, reverse=True):
        if re.search(r"(?:^|[._\-])" + re.escape(lng) + r"(?:[._\-]|$)", base, re.IGNORECASE):
            return lng
    return None


def backfill_lang_tags():
    """步骤 3:把受控 `lang:` 标签补到已有字幕素材。

    旧 bridge 在 detect_lang 修复前入库的字幕缺 lang: 标签(如 zh.srt/tr.srt 这类裸文件名
    识别不到)。只增不删;已带 lang: 或识别不到语种的跳过。返回 {updated, skipped}。"""
    updated, skipped = 0, 0
    for m in all_materials():
        if m.get("kind") != "docs" or "type:subs" not in (m.get("tags") or ""):
            continue
        old = (m.get("tags") or "")
        if any(t.strip().startswith("lang:") for t in old.split(",")):
            skipped += 1
            continue
        lg = _sub_lang(m)
        if not lg:
            skipped += 1
            continue
        new_tags = [t.strip() for t in old.split(",") if t.strip()] + ["lang:" + lg]
        update_tags(m["id"], ",".join(new_tags))
        updated += 1
    return {"updated": updated, "skipped": skipped}


def _srt_time_bounds(body):
    """返回 .srt 首句与末句的开始秒数(无则 None)。"""
    times = [m.group(1) for m in _SRT_TIME.finditer(body or "")]
    if not times:
        return None, None

    def _to_sec(ts):
        ts = ts.replace(",", ".")
        h, mm, rest = ts.split(":")
        s, ms = rest.split(".")
        return int(h) * 3600 + int(mm) * 60 + int(s) + int(ms.ljust(3, "0")[:3]) / 1000.0

    try:
        return round(_to_sec(times[0]), 3), round(_to_sec(times[-1]), 3)
    except Exception:
        return None, None


def job_transcript_info(mid):
    """返回该母版/音轨的字幕挂接信息(供理解/run 记录)。

    返回 dict: {attached_lang, other_langs, start_sec, end_sec, source_sub_path}。
    attached_lang: 实际挂到 index/asr 的源语(按 _subs_prefer_key 选);
    other_langs: 同 job 其余字幕语种代码列表(不抄正文);start/end: 挂接字幕首/末句秒数。
    """
    subs = _material_job_subs(mid)
    if not subs:
        return {"attached_lang": None, "other_langs": [], "start_sec": None,
                "end_sec": None, "source_sub_path": None}
    chosen = subs[0]
    attached = asr_sidecar_path(mid)
    attached_lang = _sub_lang(chosen) if (attached and os.path.isfile(attached)) else None
    other_langs = []
    for s in subs[1:]:
        lg = _sub_lang(s)
        if lg and lg not in other_langs:
            other_langs.append(lg)
    path = chosen.get("external_path") or ""
    if path and not os.path.isabs(path):
        path = os.path.join(HUB, path)
    start, end = (None, None)
    if path and os.path.isfile(path):
        try:
            with open(path, "r", encoding="utf-8", errors="ignore") as f:
                start, end = _srt_time_bounds(f.read())
        except OSError:
            start, end = None, None
    return {"attached_lang": attached_lang, "other_langs": other_langs,
            "start_sec": start, "end_sec": end, "source_sub_path": path or None}


# ---------- 画面描述 sidecar 解析(描述/标签/EN描述/EN标签 四行) ----------
def _parse_visual_sidecar(text):
    """解析 index/visual/<id>.txt(见 visual_runner.PROMPT)的 描述/标签/EN描述/EN标签 四行。

    对自由格式/思考前缀鲁棒:同一字段可能出现多次(思考里先拒答,后面才是真描述),
    只保留最后一条非拒答。返回 dict(zh_desc,zh_tags,en_desc,en_tags)。"""
    zh_desc = zh_tags = en_desc = en_tags = ""
    refusal = ("没有提供", "未提供", "无法观察", "无法进行描述", "请上传", "请提供")
    for line in (text or "").splitlines():
        s = line.strip()
        if not s:
            continue
        low = s.lower()
        val = s.split(":", 1)[-1].split("：", 1)[-1].strip()
        if not val or any(k in val for k in refusal):
            continue
        if low.startswith("描述") or (low.startswith("description") and "en" not in low):
            zh_desc = val
        elif low.startswith("标签") or low.startswith("tags") or low.startswith("关键字") or low.startswith("关键词"):
            zh_tags = val
        elif low.startswith("en描述") or low.startswith("en 描述") or low.startswith("en-description") \
                or low.startswith("description(en)") or low.startswith("en description"):
            en_desc = val
        elif low.startswith("en标签") or low.startswith("en 标签") or low.startswith("en-tags") \
                or low.startswith("tags(en)") or low.startswith("en tags"):
            en_tags = val
    return {"zh_desc": zh_desc, "zh_tags": zh_tags,
            "en_desc": en_desc, "en_tags": en_tags}


def _visual_is_bilingual(mid):
    """画面描述 sidecar 是否同时含简体(描述/标签)与英文(EN描述/EN标签)——步骤 1「四行齐全」。"""
    sc = visual_sidecar_path(mid)
    if not sc or not os.path.isfile(sc):
        return False
    try:
        with open(sc, encoding="utf-8", errors="ignore") as f:
            p = _parse_visual_sidecar(f.read())
    except OSError:
        return False
    return bool(p["zh_desc"] and p["en_desc"])


# ---------- 入库链路逐步状态记录(index/run/<id>.json) ----------
def write_run_record(mid, steps=None):
    """写该素材的入库链路状态记录(步骤键用英文,见步骤 12:thumb/tech/describe/ocr/visual/shots/phash/asr)。

    steps: 可传 auto_process_material 返回的 {步名:结果};为 None 时按 pending_processing 推导。
    同时记录字幕挂接语种与同 job 未挂语种。返回记录 dict。"""
    m = get_material(mid)
    if not m:
        return {"id": mid, "status": "not_found"}
    path = run_record_path(mid)
    if not path:
        return {"id": mid, "status": "bad_id"}
    kind = m.get("kind")
    vis = kind in VISUAL_KINDS
    rec = {"id": mid, "kind": kind, "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
           "runnable": vis, "steps": {}, "transcript": {"attached_lang": None,
           "other_langs": [], "start_sec": None, "end_sec": None},
           "bad_file": False, "bad_reason": None}
    if vis:
        if steps:
            step_status = {}
            for name, r in (steps or {}).items():
                if isinstance(r, dict):
                    step_status[name] = r.get("status", "ok")
                else:
                    step_status[name] = "ok" if r else "error"
            rec["steps"] = step_status
        else:
            pend = pending_processing(mid)
            rec["steps"] = {k: ("missing" if v else "ok") for k, v in pend.items()}
        info = job_transcript_info(mid)
        rec["transcript"] = info
        src = _abs_source(m)
        if src and not os.path.isfile(src):
            rec["bad_file"] = True
            rec["bad_reason"] = "source_missing"
        elif src is None:
            rec["bad_file"] = True
            rec["bad_reason"] = "no_source_path"
    os.makedirs(os.path.join(INDEX_DIR, "run"), exist_ok=True)
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(rec, f, ensure_ascii=False, indent=2)
    except OSError:
        return rec
    return rec


def read_run_record(mid):
    path = run_record_path(mid)
    if not path or not os.path.isfile(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


# ---------- 结构化理解记录(index/understand/<id>.json) ----------
def write_understand_record(mid):
    """汇总已有 sidecar 为该素材写理解记录(步骤 4):画面中英、台词语种与起止、画质、人物、版权。

    不把这份 JSON 抄进 description(仍走 sidecar 与主排序分离,铁律)。返回记录 dict。"""
    m = get_material(mid)
    if not m:
        return {"id": mid, "status": "not_found"}
    path = understand_record_path(mid)
    if not path:
        return {"id": mid, "status": "bad_id"}
    info = job_transcript_info(mid)
    sc = visual_sidecar_path(mid)
    viz = {"zh_desc": "", "zh_tags": "", "en_desc": "", "en_tags": ""}
    if sc and os.path.isfile(sc):
        try:
            with open(sc, encoding="utf-8", errors="ignore") as f:
                viz = _parse_visual_sidecar(f.read())
        except OSError:
            pass
    src = _abs_source(m)
    quality = "unusable" if (src and not os.path.isfile(src)) or src is None else "ok"
    rec = {
        "id": mid, "kind": m.get("kind"),
        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "speech": {
            "lang": info.get("attached_lang"),
            "start_sec": info.get("start_sec"),
            "end_sec": info.get("end_sec"),
            "other_langs": info.get("other_langs") or [],
        },
        "visual_zh": {"description": viz["zh_desc"], "tags": viz["zh_tags"]},
        "visual_en": {"description": viz["en_desc"], "tags": viz["en_tags"]},
        "visual_bilingual": bool(viz["zh_desc"] and viz["en_desc"]),
        "quality": quality,
        "people": "unknown",
        "rights": "own",
        "reviewed": False,
    }
    os.makedirs(os.path.join(INDEX_DIR, "understand"), exist_ok=True)
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(rec, f, ensure_ascii=False, indent=2)
    except OSError:
        return rec
    return rec


def read_understand_record(mid):
    path = understand_record_path(mid)
    if not path or not os.path.isfile(path):
        return None
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def set_reviewed(mid, value=True):
    """人工复核后把 reviewed 置真(默认 false,不进主排序,见步骤 5)。"""
    rec = read_understand_record(mid) or {"id": mid}
    rec["reviewed"] = bool(value)
    rec["reviewed_at"] = time.strftime("%Y-%m-%dT%H:%M:%S")
    path = understand_record_path(mid)
    if not path:
        return rec
    os.makedirs(os.path.join(INDEX_DIR, "understand"), exist_ok=True)
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(rec, f, ensure_ascii=False, indent=2)
    except OSError:
        pass
    return rec


# ---------- 运营汇总(步骤 9:按语种拆开计数) ----------
def ops_summary():
    """运营汇总:画面中英双行齐全数、源语已挂接数、各 lang: 字幕数、坏文件数、导出次数、反馈采纳率。

    语种计数与库内 `lang:` 标签一致;另含英文问句(chicken wings)与 lang:ja 过滤两条不进旧门禁分母的检查。"""
    mats = all_materials()
    visual_bilingual = sum(1 for m in mats
                           if m.get("kind") in VISUAL_KINDS and _visual_is_bilingual(m["id"]))
    source_attached = 0
    for m in mats:
        if m.get("kind") in ("videos", "audio"):
            ap = asr_sidecar_path(m["id"])
            if ap and os.path.isfile(ap):
                source_attached += 1
    per_lang = {c: 0 for c in SITE_LANGS}
    for m in mats:
        if m.get("kind") != "docs" or "type:subs" not in (m.get("tags") or ""):
            continue
        lg = _sub_lang(m)
        if lg and lg in per_lang:
            per_lang[lg] += 1
    bad_files = 0
    for m in mats:
        src = _abs_source(m)
        if (src and not os.path.isfile(src)) or src is None:
            bad_files += 1
    deliveries_dir = os.path.join(INDEX_DIR, "agent_workspace", "deliveries")
    exports = 0
    if os.path.isdir(deliveries_dir):
        for _, _, fs in os.walk(deliveries_dir):
            exports += len(fs)
    fb = learning_summary()
    total_fb = fb.get("total", 0)
    accepted = sum(d.get("accepted", 0) for d in fb.get("by_action", {}).values())
    feedback_rate = round(accepted / total_fb, 3) if total_fb else 0.0
    # 不进旧门禁分母的两条检查
    eng_rows = search("chicken wings", limit=5) if "search" in globals() else []
    ja_rows = search("", tag="lang:ja", limit=50) if "search" in globals() else []
    return {
        "total_materials": len(mats),
        "visual_bilingual": visual_bilingual,
        "source_attached": source_attached,
        "per_lang_subs": per_lang,
        "bad_files": bad_files,
        "exports": exports,
        "feedback_total": total_fb,
        "feedback_accepted": accepted,
        "feedback_rate": feedback_rate,
        "check_english_query_chicken_wings_top": [r["id"] for r in eng_rows[:5]],
        "check_lang_ja_subs": len(ja_rows),
    }


def _ocr_python():
    """承载 rapidocr 的 python 解释器:优先 VITUAL_OCR_PYTHON,自动发现 SP venv。
    找不到返回 None(OCR 能力优雅缺位,其余功能不受影响)。"""
    env = os.environ.get("VITUAL_OCR_PYTHON", "").strip()
    if env and os.path.isfile(env):
        return env
    cand = os.path.join(os.path.dirname(HUB), "subtitle_pipeline", ".venv",
                        "Scripts", "python.exe")
    return cand if os.path.isfile(cand) else None


def _ffprobe_path():
    exe = ffmpeg_path()
    if not exe:
        return None
    cand = os.path.join(os.path.dirname(exe), "ffprobe.exe")
    if os.name != "nt":
        cand = cand.replace(".exe", "")
    return cand if os.path.isfile(cand) else None


# ffmpeg/ffprobe 的 image2 demuxer 会把输入路径里的 %/[/{ 等当"序列图模式"元字符,
# 于是合法单图被当成图序列、报 "Could find no file ... index in the range 0-4"
# (实测 frame_extract_failed;复制成简单名即 rc=0)。下面这些喂媒体源的站点统一走
# _run_ffmpeg_safe:仅当 argv 里某个**已存在的输入文件**含这些字符时,才复制到安全
# 临时名(保留扩展名,ffmpeg 据此选 demuxer)再跑、用完即删。正常路径零改动,行为透明。
_FFMPEG_PATTERN_CHARS = "%[]{}"


def _needs_safe_src(p):
    return isinstance(p, str) and bool(p) and any(c in p for c in _FFMPEG_PATTERN_CHARS)


def _run_ffmpeg_safe(argv, **kw):
    """subprocess.run 的透明包装:把含 image2 模式元字符的输入文件复制到安全临时名。

    跳过 argv[0](可执行路径);只复制"已存在且含问题字符"的参数。返回 CompletedProcess,
    语义与 subprocess.run 一致;临时文件在 finally 中删除,异常也不泄漏。"""
    import tempfile
    new = list(argv)
    tmps = []
    try:
        for i in range(1, len(new)):
            a = new[i]
            if _needs_safe_src(a) and os.path.isfile(a):
                ext = os.path.splitext(a)[1] or ".bin"
                fd, tmp = tempfile.mkstemp(prefix="hub_ffsrc_", suffix=ext)
                os.close(fd)
                try:
                    shutil.copyfile(a, tmp)
                except OSError:
                    try:
                        os.remove(tmp)
                    except OSError:
                        pass
                    continue
                tmps.append(tmp)
                new[i] = tmp
        return subprocess.run(new, **kw)
    finally:
        for t in tmps:
            try:
                os.remove(t)
            except OSError:
                pass


def _probe_duration(path):
    """视频时长(秒);探测失败返回 0(退化为只抽 1 帧)。"""
    exe = _ffprobe_path()
    if not exe:
        return 0.0
    flags = 0x08000000 if os.name == "nt" else 0
    try:
        p = _run_ffmpeg_safe(
            [exe, "-v", "error", "-show_entries", "format=duration",
             "-of", "default=noprint_wrappers=1:nokey=1", path],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=30, creationflags=flags)
        return float((p.stdout or b"0").decode("utf-8", "ignore").strip() or 0)
    except Exception:
        return 0.0


def _parse_ocr_runner_stdout(raw):
    """解析 ocr_runner.py 的 stdout JSON(容忍前置日志:取最后一个 '{' 起的 JSON)。"""
    s = (raw or "").decode("utf-8", "ignore")
    i = s.find("[")
    j = s.rfind("]")
    if i < 0 or j <= i:
        return None
    try:
        data = json.loads(s[i:j + 1])
        return data if isinstance(data, list) else None
    except Exception:
        return None


_OCR_LOW_CONF = 0.7   # P3：OCR 行置信度低于此值计为"待复核"


def ocr_material(mid, frames=5, force=False):
    """对视频/图片素材做画面 OCR(离线,rapidocr 由 SP venv 提供):
    ffmpeg 采样帧 → ocr_runner 子进程识别 → 文本落 sidecar `index/ocr/<id>.txt`
    画面文字由此可检索:语义(稠密)由 `doc_text` 读 sidecar 收录;词法由 `_score` 的
    OCR 独立低权重通道(0.35)命中稀有字符串;全文分块检索由 `_material_text` 收录。
    刻意**不写 DB description 列**——该列被 `_score` 按 1.5 权重计分,写入自由字幕
    文本会稀释常规排序(实测 240 条批量 OCR 后门禁 ndcg 0.84→0.80)。
    幂等:已有 sidecar 且未 force 时直接返回 cached。变更记入 history 审计。"""
    m = get_material(mid)
    if not m:
        return {"id": mid, "status": "error", "reason": "not_found"}
    if m.get("kind") not in VISUAL_KINDS:
        return {"id": mid, "status": "skipped", "reason": f"kind={m.get('kind')}"}
    sc = ocr_sidecar_path(mid)
    if not sc:
        return {"id": mid, "status": "error", "reason": "bad_id"}
    if os.path.isfile(sc) and not force:
        return {"id": mid, "status": "cached", "chars": os.path.getsize(sc)}
    src = _abs_source(m)
    if not src or not os.path.exists(src):
        return {"id": mid, "status": "error", "reason": "source_missing"}
    exe = ffmpeg_path()
    ocr_py = _ocr_python()
    runner = os.path.join(HUB, "ocr_runner.py")
    if not exe:
        return {"id": mid, "status": "skipped", "reason": "no_ffmpeg"}
    if not ocr_py:
        return {"id": mid, "status": "skipped", "reason": "no_ocr_python"}
    if m["kind"] == "images":
        # 统一经 ffmpeg 标准化成 jpg 再识别:GIF(动图)/HEIC 等格式 cv2/RapidOCR 读不了,
        # 而 ffmpeg 对所有图片格式通吃(GIF 取首帧动图起点);jpg/png 也顺手统一压缩带宽。
        flags = 0x08000000 if os.name == "nt" else 0
        std = os.path.join(OCR_DIR, "_f0.jpg")
        cmd = [exe, "-v", "error", "-y", "-i", src, "-frames:v", "1",
               "-vf", "scale=1280:-2", "-strict", "unofficial", "-q:v", "4", std]
        try:
            _run_ffmpeg_safe(cmd, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=60,
                           creationflags=flags)
        except Exception:
            std = None
        if not std or not os.path.exists(std) or os.path.getsize(std) == 0:
            return {"id": mid, "status": "error", "reason": "frame_extract_failed"}
        imgs, stamps = [(std, 0.0)], [None]
    else:
        dur = _probe_duration(src)
        frames = max(1, min(int(frames or 5), 10))
        if dur > 0.5:
            stamps = [round(dur * f, 2) for f in (0.1, 0.3, 0.5, 0.7, 0.9)][:frames]
        else:
            stamps = [0.0]
        flags = 0x08000000 if os.name == "nt" else 0
        imgs = []
        for i, t in enumerate(stamps):
            out = os.path.join(OCR_DIR, f"_f{i}.jpg")
            cmd = [exe, "-v", "error", "-y", "-ss", str(t), "-i", src,
                   "-frames:v", "1", "-vf", "scale=960:-2", "-strict", "unofficial",
                   "-q:v", "4", out]
            try:
                _run_ffmpeg_safe(cmd, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=60,
                               creationflags=flags)
            except Exception:
                continue
            if os.path.exists(out) and os.path.getsize(out) > 0:
                imgs.append((out, t))
        if not imgs:
            return {"id": mid, "status": "error", "reason": "frame_extract_failed"}
    try:
        env = dict(os.environ, PYTHONIOENCODING="utf-8")   # 防 GBK 管道乱码(双保险)
        p = subprocess.run([ocr_py, runner] + [f for f, _ in imgs],
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                           timeout=600, creationflags=0x08000000 if os.name == "nt" else 0,
                           env=env)
        data = _parse_ocr_runner_stdout(p.stdout)
    except Exception:
        data = None
    if data is None:
        return {"id": mid, "status": "error", "reason": "ocr_runner_failed"}
    by_file = {d.get("file", ""): d for d in data}
    lines = []
    detail = []          # P3：结构化 bbox/置信，落 .json sidecar 供定位与复核
    total = 0
    low_conf = 0
    for f, t in imgs:
        d = by_file.get(f) or {}
        txt = (d.get("text") or "").strip()
        if txt:
            tag = f"[{t}s] " if t is not None else ""
            lines.append(f"{tag}{txt}")
            total += len(txt)
        for ln in (d.get("lines") or []):
            s = ln.get("score")
            if s is not None and float(s) < _OCR_LOW_CONF:
                low_conf += 1
        detail.append({"t": t, "file": os.path.basename(f),
                       "lines": d.get("lines") or []})
        try:
            if f != src:
                os.remove(f)                     # 清理临时抽帧
        except OSError:
            pass
    os.makedirs(OCR_DIR, exist_ok=True)
    with open(sc, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    # P3：结构化明细（bbox + 置信）落 .json sidecar，供下游定位画面文字与低置信复核；
    # 与检索用的 .txt 分离，不影响三路检索与门禁。
    det = ocr_detail_path(mid)
    if det:
        try:
            with open(det, "w", encoding="utf-8") as f:
                json.dump({"id": mid, "frames": detail,
                           "low_conf_lines": low_conf,
                           "low_conf_threshold": _OCR_LOW_CONF},
                          f, ensure_ascii=False, indent=1)
        except OSError:
            det = None
    _OCR_TEXT_CACHE.pop(mid, None)      # sidecar 已更新,失效进程内缓存
    _sync_material_vector(mid)          # 向量失效闭环:OCR 文本变了立即重嵌
    # OCR 文本只落 sidecar(index/ocr/<id>.txt),由语义 doc_text 读取参与稠密检索;
    # 不写进 DB description 列——否则自由字幕文本进入词法 SQL 检索(_score 读 description)
    # 会稀释门禁/查询排序(实测 240 条批量 OCR 后 ndcg 0.84→0.80)。
    log_history("app", "ocr", mid, f"frames={len(imgs)} chars={total}")
    return {"id": mid, "status": "ok", "frames": len(imgs), "chars": total,
            "low_conf_lines": low_conf, "detail": det,
            "sample": "\n".join(lines)[:200]}


def ocr_all(limit=0, force=False):
    """批量 OCR:对全部视频/图片素材补齐 sidecar(默认跳过已有)。"""
    out = []
    ms = [m for m in all_materials() if m.get("kind") in VISUAL_KINDS]
    if limit:
        ms = ms[:limit]
    for m in ms:
        sc = ocr_sidecar_path(m["id"])
        if not force and sc and os.path.isfile(sc):
            continue
        out.append(ocr_material(m["id"], force=force))
    return out


# ---------- 画面描述(对齐 §16.2 Job4「多模态模型读关键帧,生成画面描述/标签」,见最佳实践) ----------
def _parse_visual_runner_stdout(raw):
    """解析 visual_runner.py 的 stdout JSON(容忍前置日志:取第一个 '[' 起的 JSON 数组)。"""
    s = (raw or "").decode("utf-8", "ignore")
    i = s.find("[")
    j = s.rfind("]")
    if i < 0 or j <= i:
        return None
    try:
        data = json.loads(s[i:j + 1])
        return data if isinstance(data, list) else None
    except Exception:
        return None


def _visual_python():
    """承载视觉推理的 python 解释器:用 materials_hub 自身 python(VLM 走 ollama HTTP,
    零第三方依赖);优先 VITUAL_VISUAL_PYTHON。找不到返回 None(能力优雅缺位)。"""
    env = os.environ.get("VITUAL_VISUAL_PYTHON", "").strip()
    if env and os.path.isfile(env):
        return env
    return sys.executable


def _grab_frame(exe, src, t, dst, vf, flags):
    """抽出一帧。先快速 seek；空文件再改为先解码再 seek（部分成片快进会写出 0 字节）。"""
    strict = ["-strict", "unofficial"]
    attempts = (
        [exe, "-v", "error", "-y", "-ss", str(t), "-i", src,
         "-frames:v", "1", "-vf", vf, *strict, "-q:v", "4", dst],
        [exe, "-v", "error", "-y", "-i", src, "-ss", str(t),
         "-frames:v", "1", "-vf", vf, *strict, "-q:v", "4", dst],
    )
    for cmd in attempts:
        try:
            _run_ffmpeg_safe(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           timeout=90, creationflags=flags)
        except Exception:
            pass
        if os.path.isfile(dst) and os.path.getsize(dst) > 0:
            return True
        try:
            if os.path.isfile(dst):
                os.remove(dst)
        except OSError:
            pass
    return False


def visual_material(mid, frames=3, force=False):
    """对视频/图片素材做画面描述(离线,本地多模态 VLM gemma4:e2b via ollama):
    ffmpeg 采样帧 → visual_runner 子进程调用 ollama 生成「画面描述+标签」→ 落 sidecar
    `index/visual/<id>.txt`。画面内容(物体/场景/动作)由此可检索:语义(稠密)由 `doc_text`
    读 sidecar;词法由 `_score` 的 visual 独立低权重通道(0.35)命中稀有画面词;全文分块检索
    由 `_material_text` 收录。刻意**不写 DB description 列**——该列被 `_score` 按 1.5 权重
    计分,写入自由描述文本会稀释常规排序(同 OCR 教训:实测 240 条批量 OCR 写 description 后
    门禁 ndcg 0.84→0.80)。幂等:已有 sidecar 且未 force 时直接返回 cached。记 history 审计。"""
    m = get_material(mid)
    if not m:
        return {"id": mid, "status": "error", "reason": "not_found"}
    if m.get("kind") not in VISUAL_KINDS:
        return {"id": mid, "status": "skipped", "reason": f"kind={m.get('kind')}"}
    sc = visual_sidecar_path(mid)
    if not sc:
        return {"id": mid, "status": "error", "reason": "bad_id"}
    if os.path.isfile(sc) and not force:
        return {"id": mid, "status": "cached", "chars": os.path.getsize(sc)}
    src = _abs_source(m)
    if not src or not os.path.exists(src):
        return {"id": mid, "status": "error", "reason": "source_missing"}
    exe = ffmpeg_path()
    vis_py = _visual_python()
    runner = os.path.join(HUB, "visual_runner.py")
    if not exe:
        return {"id": mid, "status": "skipped", "reason": "no_ffmpeg"}
    if not vis_py or not os.path.isfile(runner):
        return {"id": mid, "status": "skipped", "reason": "no_visual_runner"}
    flags = 0x08000000 if os.name == "nt" else 0
    # -strict unofficial:mjpeg 编码 yuv420p(非 full-range)在新版 ffmpeg(≥7)默认拒绝,
    # 报 "Non full-range YUV is non-standard";声明 unofficial 兼容旧版行为,抽帧不再依赖
    # 编码器是否恰好自动协商出 yuvj420p(带 -vf scale 时协商不到,必现 frame_extract_failed)。
    STRICT = ["-strict", "unofficial"]
    if m["kind"] == "images":
        std = os.path.join(VISUAL_DIR, "_f0.jpg")
        cmd = [exe, "-v", "error", "-y", "-i", src, "-frames:v", "1",
               "-vf", "scale=1280:-2", *STRICT, "-q:v", "4", std]
        try:
            _run_ffmpeg_safe(cmd, stdout=subprocess.DEVNULL,
                           stderr=subprocess.DEVNULL, timeout=60,
                           creationflags=flags)
        except Exception:
            std = None
        if not std or not os.path.exists(std) or os.path.getsize(std) == 0:
            return {"id": mid, "status": "error", "reason": "frame_extract_failed"}
        imgs, stamps = [(std, None)], [None]
    else:
        dur = _probe_duration(src)
        frames = max(1, min(int(frames or 3), 10))
        if dur > 0.5:
            stamps = [round(dur * f, 2) for f in (0.1, 0.3, 0.5, 0.7, 0.9)][:frames]
        else:
            stamps = [0.0]
        imgs = []
        for i, t in enumerate(stamps):
            out = os.path.join(VISUAL_DIR, f"_f{i}.jpg")
            if _grab_frame(exe, src, t, out, "scale=960:-2", flags):
                imgs.append((out, t))
        if not imgs:
            # 时长头很大但后段没有画面（截断文件）时，再试开头几秒。
            for i, t in enumerate((0.5, 1.0, 2.0)):
                out = os.path.join(VISUAL_DIR, f"_f{i}.jpg")
                if _grab_frame(exe, src, t, out, "scale=960:-2", flags):
                    imgs.append((out, t))
        if not imgs:
            return {"id": mid, "status": "error", "reason": "frame_extract_failed"}
    try:
        env = dict(os.environ, PYTHONIOENCODING="utf-8")   # 防 GBK 管道乱码(双保险)
        p = subprocess.run([vis_py, runner] + [f for f, _ in imgs],
                           stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                           timeout=600, creationflags=0x08000000 if os.name == "nt" else 0,
                           env=env)
        data = _parse_visual_runner_stdout(p.stdout)
    except Exception:
        data = None
    if data is None:
        return {"id": mid, "status": "error", "reason": "visual_runner_failed"}
    by_file = {d.get("file", ""): d for d in data}
    lines = []
    total = 0
    for f, t in imgs:
        d = by_file.get(f) or {}
        txt = (d.get("text") or "").strip()
        if txt:
            tag = f"[{t}s] " if t is not None else ""
            lines.append(f"{tag}{txt}")
            total += len(txt)
        try:
            if f != src:
                os.remove(f)                     # 清理临时抽帧
        except OSError:
            pass
    if not lines:
        # VLM 全部失败(如 ollama 未起/模型缺失):不写空 sidecar,保持能力缺位可重试
        return {"id": mid, "status": "skipped", "reason": "vlm_empty",
                "detail": (by_file and by_file.get(list(by_file)[0], {}).get("error")) or ""}
    os.makedirs(VISUAL_DIR, exist_ok=True)
    with open(sc, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    _VISUAL_TEXT_CACHE.pop(mid, None)     # sidecar 已更新,失效进程内缓存
    _sync_material_vector(mid)            # 向量失效闭环:画面描述变了立即重嵌
    # VLM∩SigLIP 互验闸门:画面描述刚更新,立刻对该素材重跑受控词表 zero-shot 打标
    # (VLM 标签与 SigLIP2 打分交叉验证)。失败静默——自动链不能被附加步骤拖死;
    # image 向量未建时 build_auto_tags 会记 missing_vec,下次 vtag 全量跑会兜底。
    if os.environ.get("VITUAL_AUTOTAG_ON_VISUAL", "1").strip().lower() not in (
            "0", "false", "no"):
        try:
            build_auto_tags(mids=[mid], force=True)   # visual 文本已变,verified 闸门须重算
        except Exception:
            pass
    # 画面描述只落 sidecar(index/visual/<id>.txt),由语义 doc_text / 词法低权重 / 全文分块三路
    # 径收录;不写进 DB description 列(否则自由描述文本稀释精确 token 排序,同 OCR 教训)。
    log_history("app", "visual", mid, f"frames={len(imgs)} chars={total}")
    return {"id": mid, "status": "ok", "frames": len(imgs), "chars": total,
            "sample": "\n".join(lines)[:200]}


def visual_all(limit=0, force=False):
    """批量画面描述:对全部视频/图片素材补齐 sidecar(默认跳过已有)。"""
    out = []
    ms = [m for m in all_materials() if m.get("kind") in VISUAL_KINDS]
    if limit:
        ms = ms[:limit]
    for m in ms:
        sc = visual_sidecar_path(m["id"])
        if not force and sc and os.path.isfile(sc):
            continue
        out.append(visual_material(m["id"], force=force))
    return out


# ---------- 受控词表 zero-shot 自动标签(SigLIP2,2026-10-10 多模型改造) ----------
# ── 开放标签通道(打标开放化):从 VLM 画面描述抽取 tag_vocab 之外的具体实体 ──
# 对齐"受控词表 + 开放词汇"最佳实践:SigLIP2×tag_vocab 仍是零幻觉主力(verified/auto),
# 本通道把 VLM 描述里**未覆盖的具体实体**结构化成 open 标签补召回;归一层(停用词/泛化
# 黑名单/长度/去重)控噪,极低权重,绝不进 description(排序稀释铁律)。可 VITUAL_OPEN_TAG=0 关。
_OPEN_STOP = frozenset("""
a an the of in on at to with and or is are was were be been being this that these those
it its as by for from into out over under up down above below near there here then than
show shows showing shown depict depicts depicting feature features featuring appear appears
scene view shot frame camera photo photos image images picture pictures video footage
person people man woman close closeup close-up outdoors indoors background foreground
left right top bottom front back side while during before after around between
""".split())
_OPEN_GENERIC = frozenset("""
thing things object objects stuff item items something anything nothing
content subject matter type kind sort example sample color colors
""".split())


def _open_entities(vlm, vocab_en, limit=8):
    """从 VLM 英文画面描述抽取 tag_vocab 之外的具体实体(零幻觉主力之外的低权重补充)。

    归一层:小写切词 → 去停用词/泛化黑名单 → 留长度≥3 字母词 → 二元组(相邻实词,更具体,
    如 chicken wings)→ 去重、去 tag_vocab 英文已覆盖的 → 按频次取 top limit。
    返回 [{"en":..., "n":频次}, ...]。"""
    if not vlm:
        return []
    toks = [t for t in re.split(r"[^a-z]+", vlm.lower()) if t]
    keep = [t for t in toks
            if len(t) >= 3 and t not in _OPEN_STOP and t not in _OPEN_GENERIC
            and not t.isdigit()]
    from collections import Counter
    cnt, bigr = Counter(keep), Counter()
    for a, b in zip(keep, keep[1:]):
        bigr[a + " " + b] += 1
    out, seen = [], set()
    for phrase, n in list(bigr.most_common()) + list(cnt.most_common()):
        if any(w in vocab_en for w in phrase.split()):
            continue                       # tag_vocab 已覆盖 → SigLIP2 通道负责,不重复
        if phrase in seen:
            continue
        seen.add(phrase)
        out.append({"en": phrase, "n": n})
        if len(out) >= limit:
            break
    return out


def build_auto_tags(force=False, limit=0, progress=None, mids=None):
    """受控词表 zero-shot 打标:SigLIP2 图文相似度过阈值 → index/autotags/<id>.json。

    铁律:标签**只能**出自 tag_vocab.TAG_VOCAB(人工维护的中英词表)——由 SigLIP2
    对封面图打分挑选,阈值过滤,零幻觉;这解决了 VLM 自由发挥标签的精度问题。

    **VLM∩SigLIP 互验闸门**:同一标签同时出现在 VLM 画面描述(visual sidecar,
    含 VLM 自产标签)→ 记 verified(双模型互认,高可信);仅 SigLIP2 认可 → 记 auto
    (单方证据,低权重语义)。两侧都是受控词表内的词,交叉即验证。

    检索三路收录(与 OCR/visual 同构):`_score` 独立 0.35 低权重通道、doc_text 稠密、
    `_material_text` 全文;绝不写 description 列(排序稀释铁律)。
    幂等:未 force 时跳过已有 sidecar。依赖:CLIP/SigLIP2 后端 + image_embeddings 索引。
    """
    try:
        import tag_vocab
    except Exception:
        return {"available": False, "reason": "no_tag_vocab"}
    info = clip_probe(refresh=force)
    if not info.get("ok"):
        return {"available": False, "reason": "clip_unavailable", "err": info.get("err", "")}
    vocab = list(tag_vocab.TAG_VOCAB)
    if not vocab:
        return {"available": False, "reason": "empty_vocab"}
    prompts = [tag_vocab.TAG_PROMPT.format(en) for _, en in vocab]
    tvecs = _clip_embed_texts(prompts)
    if not tvecs or not tvecs[0]:
        return {"available": False, "reason": "text_embed_failed"}
    model = info.get("model") or "clip"
    try:
        min_prob = float(os.environ.get("VITUAL_AUTOTAG_MIN_PROB", "0.02"))
    except ValueError:
        min_prob = 0.02
    try:
        topk = max(1, int(os.environ.get("VITUAL_AUTOTAG_TOPK", "12") or "12"))
    except ValueError:
        topk = 12
    import math
    nv = []
    for v in tvecs:
        n = math.sqrt(sum(x * x for x in v)) or 1.0
        nv.append([x / n for x in v])
    ms = [m for m in all_materials() if m.get("kind") in VISUAL_KINDS]
    if mids:
        want = set(str(x) for x in mids)
        ms = [m for m in ms if m["id"] in want]
    if limit:
        ms = ms[:limit]
    con = _con()
    con.row_factory = sqlite3.Row
    have = {r["mid"]: _blob_to_vec(r["vec"]) for r in con.execute(
        "SELECT mid, vec FROM image_embeddings WHERE model=?", (model,)).fetchall()}
    con.close()
    done = skipped = miss = 0
    for m in ms:
        mid = m["id"]
        sc_path = autotag_sidecar_path(mid)
        if not sc_path:
            miss += 1
            continue
        if not force and os.path.isfile(sc_path):
            skipped += 1
            continue
        img = have.get(mid)
        if not img:
            miss += 1
            continue
        n = math.sqrt(sum(x * x for x in img)) or 1.0
        # SigLIP2 的图文余弦分布整体压低(实测相关对仅 0.10-0.14,CLIP 是 0.25+),
        # 绝对余弦阈值必然全灭/全混。走标准 zero-shot 分类协议:
        # softmax(100·cos) 在受控词表上归一,相关标签概率 40-93%、噪声 <3%,区分度极好。
        sims = []
        for i, v in enumerate(nv):
            sims.append([sum(a * b for a, b in zip(img, v)) / n,
                         vocab[i][0], vocab[i][1]])
        mx = max(s[0] for s in sims)
        exps = [math.exp(100.0 * (s[0] - mx)) for s in sims]
        z = sum(exps) or 1.0
        for s, e in zip(sims, exps):
            s[0] = e / z
        sims.sort(key=lambda x: -x[0])
        hits = [(p, zh, en) for p, zh, en in sims[:topk] if p >= min_prob]
        if not hits:
            miss += 1
            continue
        vlm = _visual_text(mid)
        verified, auto = [], []
        for p, zh, en in hits:
            item = {"zh": zh, "en": en, "score": round(p, 4)}
            if (zh and zh in vlm) or (en and en.lower() in vlm.lower()):
                verified.append(item)
            else:
                auto.append(item)
        # 决策模型仲裁（P1-1）：对 auto 单方证据条目用 noul 做第三方复核。
        # 仅新增 arbiter 标注，不动 verified/auto 列表（检索权重零回归）；
        # 默认关闭（未设 VITUAL_DECISION_URL），开启时一材质一次批量请求。
        arbiter_summary = "off"
        if auto and decision_endpoint():
            try:
                state = "素材名:%s\n描述:%s\n候选标签(单方 SigLIP 证据):%s" % (
                    m.get("name", ""), m.get("description", ""),
                    "、".join(x["zh"] for x in auto))
                q = {}
                for i, item in enumerate(auto):
                    q["a%d" % i] = (
                        "素材是否匹配标签「%s」？" % item["zh"],
                        "素材内容/描述与标签相符", "不相符")
                scores = decision_batch_noul(q, state)
                try:
                    thr = float(os.environ.get("VITUAL_DECISION_MIN_CONF", "0.6"))
                except ValueError:
                    thr = 0.6
                _arbiter_annotate(auto, scores, thr)
                arbiter_summary = "on"
            except Exception:
                arbiter_summary = "error"
        open_tags = []
        if os.environ.get("VITUAL_OPEN_TAG", "1").strip() not in ("0", "false", "no"):
            open_tags = _open_entities(vlm, {w for en in (e.lower() for _, e in vocab) for w in en.split()})
        data = {"model": model, "min_prob": min_prob,
                "verified": verified, "auto": auto, "arbiter": arbiter_summary,
                "open": open_tags}
        os.makedirs(AUTOTAG_DIR, exist_ok=True)
        with open(sc_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        _AUTOTAG_TEXT_CACHE.pop(mid, None)
        try:
            _sync_material_vector(mid)      # 向量失效闭环:标签变了立即重嵌 doc_text
        except Exception:
            pass
        done += 1
        if progress:
            try:
                progress(mid, done)
            except Exception:
                pass
    return {"available": True, "model": model, "embedded": done,
            "skipped": skipped, "missing_vec": miss, "vocab": len(vocab),
            "min_prob": min_prob}


# ---------- 结构化实体倒排(Netflix §8 P1-1:受控词表 → 可组合实体索引) ----------
def entity_inverted_path():
    """结构化实体倒排索引路径(index/entity/entity_inverted.json;派生数据,可随时重建)。"""
    return os.path.join(INDEX_DIR, "entity", "entity_inverted.json")


def _material_entities(mid, vocab_map):
    """从一条素材抽取受控词表实体(中文键):来源 = autotags sidecar(verified/auto)。"""
    ents = set()
    sc = autotag_sidecar_path(mid)
    if sc and os.path.isfile(sc):
        try:
            with open(sc, encoding="utf-8") as f:
                data = json.load(f)
            for grp in ("verified", "auto"):
                for it in (data.get(grp) or []):
                    zh = it.get("zh")
                    if zh in vocab_map:
                        ents.add(zh)
        except Exception:
            pass
    return ents


def build_entity_inverted_index(force=False):
    """把受控词表实体(SigLIP2/VLM 已打标进 autotags)建成全局可组合倒排索引。

    落点: `index/entity/entity_inverted.json` = {entities:{cn:[ids]}, vocab_en:{en:cn}, built}。
    设计:实体受 tag_vocab 约束(零幻觉);AND/OR 组合约束供检索做「实体标签做约束过滤」
    (Netflix 最佳实践)。幂等;只读写派生 sidecar,不碰任何素材主数据。
    依赖 tag_vocab + autotags sidecar(需先 `cli.py vtag` 打标)。"""
    try:
        import tag_vocab
    except Exception:
        return {"available": False, "reason": "no_tag_vocab"}
    vocab_map = {zh: en for zh, en in tag_vocab.TAG_VOCAB}
    inv = {}
    for m in all_materials():
        mid = m["id"]
        ents = _material_entities(mid, vocab_map)
        for tag in (m.get("tags") or "").split(","):
            tag = tag.strip()
            if tag in vocab_map:
                ents.add(tag)
        for cn in ents:
            inv.setdefault(cn, []).append(mid)
    out = {cn: sorted(set(ids)) for cn, ids in inv.items()}
    path = entity_inverted_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump({"entities": out,
                   "vocab_en": {en: cn for cn, en in vocab_map.items()},
                   "built": time.strftime("%Y-%m-%dT%H:%M:%S")},
                  f, ensure_ascii=False, indent=1)
    total = len({i for ids in out.values() for i in ids})
    return {"available": True, "entities": len(out),
            "materials_with_entities": total}


def load_entity_inverted():
    """读实体倒排索引;不存在返回 None。"""
    p = entity_inverted_path()
    if not p or not os.path.isfile(p):
        return None
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def entity_search(entities, op="and", limit=20):
    """结构化实体组合查询(Netflix 最佳实践:实体标签做约束过滤)。

    多实体可组合 AND/OR 约束: `entity_search(["红烧鸡翅","鸡翅"], op="and")`
    返回同时含两实体的素材。纯独立召回通道,不改主检索 `search()`。
    返回 [{id, matched:[cn...]}],按 id 稳定排序。"""
    data = load_entity_inverted()
    if not data:
        return []
    inv = data.get("entities", {})
    vocab_en = data.get("vocab_en", {})
    if isinstance(entities, str):
        entities = [entities]

    def _resolve(tok):
        t = (tok or "").strip().lower()
        if not t:
            return None
        if t in inv:
            return t
        if t in vocab_en:
            return vocab_en[t]
        return None

    keys = []
    for raw in re.split(r"[\s,+/]+", " ".join(entities)):
        k = _resolve(raw)
        if k:
            keys.append(k)
    if not keys:
        return []
    sets = [set(inv[k]) for k in keys]
    if op == "or":
        ids = set().union(*sets)
    elif len(sets) > 1:
        ids = set.intersection(*sets)
    else:
        ids = sets[0]
    return [{"id": mid, "matched": keys} for mid in sorted(ids)[:limit]]


# ---------- 镜头索引(ffmpeg 场景检测,片段级输出,供下游剪辑 Agent 按片段调用) ----------
def shot_index_path(mid):
    """素材的镜头索引 sidecar 路径(index/shots/<id>.json;派生数据,可随时重建)。
    mid 含路径分隔符/冒号/点或为空 → None(防路径拼接注入,与 ocr_sidecar_path 同构)。"""
    mid = str(mid or "").strip()
    if not mid or any(c in mid for c in "\\/.:"):
        return None                              # 防路径拼接注入
    return os.path.join(SHOT_DIR, mid + ".json")


# 主阈值 + 过稀/过密再调。注意:showinfo 必须在 -v info 才有 pts_time;
# -v warning/error 会吞掉 Parsed_showinfo(实测 0 切点 → 误走 interval)。
_SHOT_PRIMARY = 0.30
_SHOT_FALLBACK_LOW = (0.20, 0.15)     # 主档 0 切点再放宽
_SHOT_FALLBACK_HIGH = (0.40, 0.50)    # 切点过多再收紧


def _ffmpeg_scene_cuts(exe, src, threshold):
    """跑一遍 ffmpeg 场景检测,返回切点列表(秒,升序去重)。

    用 select='gt(scene,t)' 过滤镜头切换帧,showinfo 把被选中的帧打印到 stderr,
    从 stderr 解析 `pts_time:([0-9.]+)` 即切点。子进程失败返回 None(调用方报 error)。
    日志级别必须是 info:warning 会丢掉 showinfo 行。"""
    flags = 0x08000000 if os.name == "nt" else 0          # CREATE_NO_WINDOW,避免弹黑框
    try:
        p = _run_ffmpeg_safe(
            [exe, "-v", "info", "-i", src,
             "-vf", f"select='gt(scene,{threshold})',showinfo",
             "-f", "null", "-"],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
            timeout=300, creationflags=flags)
    except Exception:
        return None
    txt = (p.stderr or b"").decode("utf-8", "ignore")
    cuts = [float(x) for x in re.findall(r"pts_time:([0-9.]+)", txt)]
    return sorted(set(cuts))


def _thin_cuts(cuts, max_n):
    """切点仍多于 max_n 时等间隔抽样,保留首尾感(下标均匀)。"""
    if max_n <= 0 or len(cuts) <= max_n:
        return cuts
    if max_n == 1:
        return [cuts[len(cuts) // 2]]
    step = (len(cuts) - 1) / float(max_n - 1)
    idxs = sorted({int(round(i * step)) for i in range(max_n)})
    return [cuts[i] for i in idxs]


def build_shot_index(mid, force=False, max_scenes=60):
    """为视频建立镜头索引:ffmpeg 场景检测 → 切点 → 片段级 start/end 时间轴,
    落 sidecar `index/shots/<id>.json`。幂等:已有 sidecar 且未 force → cached。
    变更记入 history 审计。返回 dict,状态 ∈ ok|cached|skipped|error。"""
    m = get_material(mid)
    if not m:
        return {"id": mid, "status": "error", "reason": "not_found"}
    if m.get("kind") not in VIDEO_LIKE_KINDS:
        return {"id": mid, "status": "skipped", "reason": f"kind={m.get('kind')}"}
    sc = shot_index_path(mid)
    if not sc:
        return {"id": mid, "status": "error", "reason": "bad_id"}
    if os.path.isfile(sc) and not force:
        n = 0
        try:
            with open(sc, "r", encoding="utf-8") as f:
                n = len(json.load(f).get("scenes", []))
        except Exception:
            pass
        return {"id": mid, "status": "cached", "scenes": n}
    src = _abs_source(m)
    if not src or not os.path.exists(src):
        return {"id": mid, "status": "error", "reason": "source_missing"}
    exe = ffmpeg_path()
    if not exe:
        return {"id": mid, "status": "skipped", "reason": "no_ffmpeg"}
    dur = _probe_duration(src)
    # 主档一次;0 切点再放宽;过多再收紧;仍过多则 thin(少跑全片)
    cuts = _ffmpeg_scene_cuts(exe, src, _SHOT_PRIMARY)
    if cuts is None:
        return {"id": mid, "status": "error", "reason": "ffmpeg_failed"}
    thr = _SHOT_PRIMARY
    if not cuts:
        for t in _SHOT_FALLBACK_LOW:
            c = _ffmpeg_scene_cuts(exe, src, t)
            if c is None:
                return {"id": mid, "status": "error", "reason": "ffmpeg_failed"}
            if c:
                cuts, thr = c, t
                break
    elif len(cuts) > max_scenes:
        for t in _SHOT_FALLBACK_HIGH:
            c = _ffmpeg_scene_cuts(exe, src, t)
            if c is None:
                return {"id": mid, "status": "error", "reason": "ffmpeg_failed"}
            cuts, thr = c, t
            if len(cuts) <= max_scenes:
                break
    if len(cuts) > max_scenes:
        cuts = _thin_cuts(cuts, max_scenes)
        thr = "%s+thin%d" % (thr, max_scenes)
    # 场景检测全空(长镜头/渐变):按等间隔切逻辑段,供 Agent 按时间窗调用
    if not cuts and dur and dur > 12:
        step = max(8.0, min(20.0, dur / 10.0))
        t = step
        while t < dur - 2.0:
            cuts.append(round(t, 3))
            t += step
        thr = "interval:%.1f" % step
    last = max(dur, cuts[-1] if cuts else 0.0)
    bounds = [0.0] + [c for c in cuts if 0.0 < c < last] + [last]
    scenes = [{"start": round(a, 3), "end": round(b, 3)}
              for a, b in zip(bounds, bounds[1:]) if b > a]
    if not scenes:
        if last > 0:
            scenes = [{"start": 0.0, "end": round(last, 3)}]
        else:
            # 取不到时长(dur<=0)且无切点:合成 0 秒 scene 会误导 job_checkup 误判母版
            # "有镜头",直接报错而非写假 sidecar。
            return {"id": mid, "status": "error", "reason": "no_duration"}
    os.makedirs(SHOT_DIR, exist_ok=True)
    with open(sc, "w", encoding="utf-8") as f:
        json.dump({"duration": dur, "threshold": thr, "scenes": scenes},
                  f, ensure_ascii=False)
    log_history("app", "shot_index", mid, f"scenes={len(scenes)}")
    return {"id": mid, "status": "ok", "scenes": len(scenes), "duration": dur,
            "threshold": thr, "cuts": len(cuts)}


def get_shots(mid):
    """读取镜头索引 sidecar(返回 dict);不存在/不可读返回 None。只读、不写。"""
    sc = shot_index_path(mid)
    if not sc or not os.path.isfile(sc):
        return None
    try:
        with open(sc, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def shots_all(limit=0, force=False):
    """批量镜头索引:对全部视频素材补齐(默认跳过已有 sidecar),仿 ocr_all。"""
    out = []
    ms = [m for m in all_materials() if m.get("kind") in VIDEO_LIKE_KINDS]
    if limit:
        ms = ms[:limit]
    for m in ms:
        sc = shot_index_path(m["id"])
        if not force and sc and os.path.isfile(sc):
            continue
        out.append(build_shot_index(m["id"], force=force))
    return out


# ---------- pHash 近重复检测(dHash 差异哈希:纯 Python 可算,无需 DCT) ----------
# 与 duplicates() 的 sha256 精确去重互补:感知哈希能检出转码/重采样/压缩后的同画面素材。
def phash_path(mid):
    """素材的 dHash sidecar 路径(index/phash/<id>.txt;派生数据,可随时重建)。
    mid 含路径分隔符/冒号/点或为空 → None(防路径拼接注入,与 ocr_sidecar_path 同构)。"""
    mid = str(mid or "").strip()
    if not mid or any(c in mid for c in "\\/.:"):
        return None                              # 防路径拼接注入
    return os.path.join(PHASH_DIR, mid + ".txt")


def _bytes_to_dhash(data):
    """把 72 字节(9 列×8 行,每像素 1 字节)灰度原始像素转成 64 位 dHash int。

    每行内相邻像素比较(左>右 → 该位为 1),8 行 × 8 比较 = 64 位,
    第 row*8+col 位对应第 row 行第 col 对。长度不足 72 字节 → None(帧提取失败)。"""
    if len(data) < 72:
        return None
    h = 0
    for row in range(8):
        base = row * 9
        for col in range(8):
            if data[base + col] > data[base + col + 1]:
                h |= 1 << (row * 8 + col)
    return h


def _ffmpeg_dhash_bits(exe, src):
    """用 ffmpeg 把首帧缩成 9x8 灰度原始像素,交给 _bytes_to_dhash 算 64 位 dHash。
    子进程失败或像素不足 → None。视频只取首帧(近重复检测足够)。"""
    flags = 0x08000000 if os.name == "nt" else 0          # CREATE_NO_WINDOW,避免弹黑框
    try:
        p = _run_ffmpeg_safe(
            [exe, "-v", "error", "-i", src, "-frames:v", "1",
             "-vf", "scale=9:8,format=gray", "-f", "rawvideo", "-"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=60, creationflags=flags)
    except Exception:
        return None
    return _bytes_to_dhash(p.stdout or b"")


def hamming(a, b):
    """两个 int 的汉明距离(不同位的个数)。"""
    return bin(a ^ b).count("1")


def phash_material(mid, force=False):
    """为图片/视频素材计算 dHash 感知哈希,落 sidecar `index/phash/<id>.txt`(16 位 hex)。
    幂等:已有 sidecar 且未 force → cached。变更记入 history 审计。
    返回 dict,状态 ∈ ok|cached|skipped|error(仿 ocr_material 的状态模式)。"""
    m = get_material(mid)
    if not m:
        return {"id": mid, "status": "error", "reason": "not_found"}
    if m.get("kind") not in VISUAL_KINDS:
        return {"id": mid, "status": "skipped", "reason": f"kind={m.get('kind')}"}
    sc = phash_path(mid)
    if not sc:
        return {"id": mid, "status": "error", "reason": "bad_id"}
    if os.path.isfile(sc) and not force:
        try:
            with open(sc, "r", encoding="utf-8") as f:
                return {"id": mid, "status": "cached", "hash": f.read().strip()}
        except OSError:
            pass                                  # sidecar 损坏就当没有,重算
    src = _abs_source(m)
    if not src or not os.path.exists(src):
        return {"id": mid, "status": "error", "reason": "source_missing"}
    exe = ffmpeg_path()
    if not exe:
        return {"id": mid, "status": "skipped", "reason": "no_ffmpeg"}
    bits = _ffmpeg_dhash_bits(exe, src)
    if bits is None:
        return {"id": mid, "status": "error", "reason": "frame_extract_failed"}
    hx = f"{bits:016x}"
    os.makedirs(PHASH_DIR, exist_ok=True)
    with open(sc, "w", encoding="utf-8") as f:
        f.write(hx)
    log_history("app", "phash", mid, f"hash={hx}")
    return {"id": mid, "status": "ok", "hash": hx}


def phash_all(limit=0, force=False):
    """批量 pHash:对全部图片/视频素材补齐(默认跳过已有 sidecar),仿 ocr_all。"""
    out = []
    ms = [m for m in all_materials() if m.get("kind") in VISUAL_KINDS]
    if limit:
        ms = ms[:limit]
    for m in ms:
        sc = phash_path(m["id"])
        if not force and sc and os.path.isfile(sc):
            continue
        out.append(phash_material(m["id"], force=force))
    return out


def similar_assets(mid, max_dist=10):
    """画面级近重复检测:拿自身 dHash 与库内其他素材的 sidecar 逐一算汉明距离,
    距离 ≤ max_dist 的按距离升序返回 [{"id","name","dist"}]。纯只读;
    自身无 sidecar → {"status":"no_hash"};total = 参与比较的素材数。"""
    sc = phash_path(mid)
    if not sc or not os.path.isfile(sc):
        return {"id": mid, "status": "no_hash", "similar": [], "total": 0}
    try:
        with open(sc, "r", encoding="utf-8") as f:
            mine = int(f.read().strip(), 16)
    except (OSError, ValueError):
        return {"id": mid, "status": "no_hash", "similar": [], "total": 0}
    hits, total = [], 0
    if os.path.isdir(PHASH_DIR):
        for fn in os.listdir(PHASH_DIR):
            if not fn.endswith(".txt"):
                continue
            oid = fn[:-len(".txt")]
            if oid == mid:
                continue                        # 跳过自身
            try:
                with open(os.path.join(PHASH_DIR, fn), "r", encoding="utf-8") as f:
                    other = int(f.read().strip(), 16)
            except (OSError, ValueError):
                continue                        # 坏 sidecar 不参与比较
            total += 1
            d = hamming(mine, other)
            if d <= max_dist:
                hits.append({"id": oid,
                             "name": (get_material(oid) or {}).get("name", ""),
                             "dist": d})
    hits.sort(key=lambda x: x["dist"])
    return {"id": mid, "status": "ok", "similar": hits, "total": total}


def _load_all_phashes():
    """读全部 phash sidecar → [(id, bits_int), ...]。坏文件跳过。"""
    out = []
    if not os.path.isdir(PHASH_DIR):
        return out
    for fn in os.listdir(PHASH_DIR):
        if not fn.endswith(".txt"):
            continue
        mid = fn[:-len(".txt")]
        if not mid or any(c in mid for c in "\\/:"):
            continue
        try:
            with open(os.path.join(PHASH_DIR, fn), "r", encoding="utf-8") as f:
                out.append((mid, int(f.read().strip(), 16)))
        except (OSError, ValueError):
            continue
    return out


def near_duplicate_report(max_dist=10, limit_pairs=50):
    """全库画面近重复报告(只读):扫全部 dHash sidecar,列出汉明距离≤max_dist 的对,
    并用并查集归成「一实体多引用」簇。

    返回:
      hashed      — 参与比较的 sidecar 数
      pairs       — [{a,b,dist,a_name,b_name},...] 按 dist 升序,最多 limit_pairs
      clusters    — [{ids,size,names},...] size≥2,按 size 降序
      pair_count  — 未截断前的近重复对数
    """
    try:
        max_dist = int(max_dist)
    except (TypeError, ValueError):
        max_dist = 10
    try:
        limit_pairs = int(limit_pairs)
    except (TypeError, ValueError):
        limit_pairs = 50
    items = _load_all_phashes()
    parent = {mid: mid for mid, _ in items}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    pairs = []
    n = len(items)
    for i in range(n):
        mid_a, ha = items[i]
        for j in range(i + 1, n):
            mid_b, hb = items[j]
            d = hamming(ha, hb)
            if d <= max_dist:
                union(mid_a, mid_b)
                ma = get_material(mid_a) or {}
                mb = get_material(mid_b) or {}
                pairs.append({
                    "a": mid_a, "b": mid_b, "dist": d,
                    "a_name": ma.get("name", ""), "b_name": mb.get("name", ""),
                    "a_kind": ma.get("kind", ""), "b_kind": mb.get("kind", ""),
                })
    pairs.sort(key=lambda x: (x["dist"], x["a"], x["b"]))
    pair_count = len(pairs)
    # 并查集聚簇
    buckets = {}
    for mid, _ in items:
        buckets.setdefault(find(mid), []).append(mid)
    clusters = []
    for ids in buckets.values():
        if len(ids) < 2:
            continue
        ids = sorted(ids)
        names = [(get_material(i) or {}).get("name", "") for i in ids]
        clusters.append({"ids": ids, "size": len(ids), "names": names})
    clusters.sort(key=lambda c: (-c["size"], c["ids"][0]))
    return {
        "hashed": n,
        "max_dist": max_dist,
        "pair_count": pair_count,
        "pairs": pairs[: max(0, limit_pairs)],
        "clusters": clusters,
        "cluster_count": len(clusters),
    }


def near_duplicate_check(path, max_dist=None, limit=5):
    """入库前近重复预检(P4)：待入库文件 vs 库内已有 dHash，返回近重复素材摘要。

    与 ingest_external 的 sha256 精确去重互补：这里抓「画面近似但字节不同」的
    漏网情况（同片段不同编码/转码/裁剪/压缩）。**仅提示、不阻断**——由人决定
    是否仍要入库。非视觉类/无 ffmpeg/库内无 phash sidecar 时返回空列表(零误报)。
    """
    if max_dist is None:
        try:
            max_dist = int(os.environ.get("VITUAL_INGEST_DEDUP_DIST", "10"))
        except ValueError:
            max_dist = 10
    bits = _dhash_bits_from_path(path)
    if bits is None:
        return []
    out = []
    for oid, other in _load_all_phashes():
        d = hamming(bits, other)
        if d <= max_dist:
            m = get_material(oid) or {}
            out.append({"id": oid, "dist": d, "name": m.get("name", ""),
                        "kind": m.get("kind", "")})
    out.sort(key=lambda x: (x["dist"], x["id"]))
    return out[: max(1, int(limit))]


def _clip_python():
    """承载 open_clip 的 python:优先 VITUAL_CLIP_PYTHON,否则与 OCR 同用 SP venv。"""
    env = os.environ.get("VITUAL_CLIP_PYTHON", "").strip()
    if env and os.path.isfile(env):
        return env
    return _ocr_python()


def _clip_cache_dir():
    d = (os.environ.get("VITUAL_CLIP_CACHE") or os.environ.get("OPEN_CLIP_CACHE_DIR")
         or "").strip()
    return d or os.path.join(HUB, "models", "clip")


def _clip_runner_cmd(args, timeout=600):
    """调 clip_runner.py;返回解析后的 dict。失败 → {"error": ...}。"""
    py = _clip_python()
    runner = os.path.join(HUB, "clip_runner.py")
    if not py or not os.path.isfile(runner):
        return {"error": "no_clip_python"}
    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    env.setdefault("VITUAL_CLIP_CACHE", _clip_cache_dir())
    env.setdefault("OPEN_CLIP_CACHE_DIR", env["VITUAL_CLIP_CACHE"])
    flags = 0x08000000 if os.name == "nt" else 0
    try:
        p = subprocess.run(
            [py, runner] + list(args),
            capture_output=True, timeout=timeout, env=env,
            creationflags=flags,
        )
    except Exception as e:
        return {"error": "%s: %s" % (type(e).__name__, e)}
    raw = (p.stdout or b"").decode("utf-8", "replace").strip()
    if not raw:
        err = (p.stderr or b"").decode("utf-8", "replace")[:300]
        return {"error": "empty_stdout:" + err}
    try:
        return json.loads(raw.splitlines()[-1])
    except Exception as e:
        return {"error": "bad_json:%s" % e, "raw": raw[:200]}


_CLIP_PROBE_CACHE = {"probed": False, "info": None}


def clip_probe(refresh=False):
    """探测 CLIP 后端优先级:
      1) 本地 open_clip(SP venv + 已下载权重) → backend=local
      2) VITUAL_CLIP_URL HTTP → backend=http
      否则 ok=False(以图搜图自动降级 dHash)。
    """
    if _CLIP_PROBE_CACHE["probed"] and not refresh:
        return _CLIP_PROBE_CACHE["info"]
    # HTTP 优先仅当显式要求? 否:本地优先(离线友好)
    r = _clip_runner_cmd(["probe"], timeout=120)
    if r.get("ok"):
        info = {"ok": True, "backend": "local", "model": r.get("model", ""),
                "dim": r.get("dim", 0), "device": r.get("device", ""),
                "cache": r.get("cache", ""), "url": "", "err": ""}
        _CLIP_PROBE_CACHE.update(probed=True, info=info)
        return info
    local_err = r.get("error") or r.get("hint") or "local_unavailable"
    url = (os.environ.get("VITUAL_CLIP_URL") or "").strip().rstrip("/")
    if url:
        info = {"ok": True, "backend": "http", "url": url, "model": "http",
                "dim": 0, "err": "", "local_err": local_err}
        _CLIP_PROBE_CACHE.update(probed=True, info=info)
        return info
    info = {"ok": False, "backend": "", "url": "", "model": "",
            "err": local_err, "cache": _clip_cache_dir()}
    _CLIP_PROBE_CACHE.update(probed=True, info=info)
    return info


def _dhash_bits_from_path(path):
    """任意本地图片/视频路径 → 64-bit dHash int;失败 None。"""
    if not path or not os.path.isfile(path):
        return None
    exe = ffmpeg_path()
    if not exe:
        return None
    return _ffmpeg_dhash_bits(exe, path)


def _resolve_image_query(query):
    """把 query(素材 id 或路径)解析为 (bits|None, meta dict)。"""
    q = (query or "").strip().strip('"')
    meta = {"query": q, "source": ""}
    if not q:
        return None, {**meta, "error": "empty_query"}
    sc = phash_path(q)
    if sc and os.path.isfile(sc):
        try:
            with open(sc, "r", encoding="utf-8") as f:
                return int(f.read().strip(), 16), {**meta, "source": "sidecar", "id": q}
        except (OSError, ValueError):
            pass
    m = get_material(q)
    if m:
        src = _abs_source(m)
        bits = _dhash_bits_from_path(src)
        if bits is not None:
            return bits, {**meta, "source": "material", "id": q, "path": src}
        return None, {**meta, "error": "hash_failed", "id": q, "path": src or ""}
    path = os.path.abspath(q) if not os.path.isabs(q) else q
    if os.path.isfile(path):
        if not external_path_allowed(path):
            return None, {**meta, "error": "path_not_allowed", "path": path}
        bits = _dhash_bits_from_path(path)
        if bits is not None:
            return bits, {**meta, "source": "path", "path": path}
        return None, {**meta, "error": "hash_failed", "path": path}
    return None, {**meta, "error": "not_found"}


def _clip_visual_path(m):
    """素材用于 CLIP 的画面路径:优先封面 jpg,否则图片源文件,视频则抽 1 帧到临时。"""
    mid = m["id"]
    tp = thumb_path(mid)
    if tp and os.path.isfile(tp) and os.path.getsize(tp) > 0:
        return tp, "thumb"
    src = _abs_source(m) or ""
    if m.get("kind") == "images" and src and os.path.isfile(src):
        return src, "source"
    # anim(gif) 也走抽帧:多帧序列直读易失败,此前漏掉该分支导致 GIF 永远 how=missing
    if m.get("kind") in VIDEO_LIKE_KINDS and src and os.path.isfile(src):
        # 无封面时临时抽一帧(不污染 thumbs 失败标记)
        exe = ffmpeg_path()
        if not exe:
            return "", "no_ffmpeg"
        os.makedirs(os.path.join(INDEX_DIR, "_clip_frames"), exist_ok=True)
        dst = os.path.join(INDEX_DIR, "_clip_frames", mid + ".jpg")
        if not (os.path.isfile(dst) and os.path.getsize(dst) > 0):
            flags = 0x08000000 if os.name == "nt" else 0
            try:
                _run_ffmpeg_safe(
                    [exe, "-v", "error", "-y", "-i", src, "-frames:v", "1",
                     "-vf", "scale=224:-2", "-strict", "unofficial", "-q:v", "4", dst],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    timeout=60, creationflags=flags,
                )
            except Exception:
                return "", "frame_fail"
        if os.path.isfile(dst) and os.path.getsize(dst) > 0:
            return dst, "frame"
    return "", "missing"


def _clip_embed_images(paths):
    """批量嵌图。返回 list[list[float]|None]。"""
    if not paths:
        return []
    info = clip_probe()
    if not info["ok"]:
        return [None] * len(paths)
    if info.get("backend") == "http":
        out = []
        for p in paths:
            out.append(_clip_embed_image_http(p))
        return out
    r = _clip_runner_cmd(["embed-image"] + list(paths), timeout=max(120, 30 * len(paths)))
    if r.get("error"):
        return [None] * len(paths)
    vecs = r.get("vectors") or []
    # 对齐长度
    while len(vecs) < len(paths):
        vecs.append(None)
    return vecs[:len(paths)]


def _clip_embed_texts(texts):
    if not texts:
        return []
    info = clip_probe()
    if not info["ok"]:
        return [None] * len(texts)
    if info.get("backend") == "http":
        return [_clip_embed_text_http(t) for t in texts]
    r = _clip_runner_cmd(["embed-text"] + list(texts), timeout=120)
    if r.get("error"):
        return [None] * len(texts)
    vecs = r.get("vectors") or []
    while len(vecs) < len(texts):
        vecs.append(None)
    return vecs[:len(texts)]


def _clip_embed_image_http(path):
    info = clip_probe()
    if not info.get("url"):
        return None
    try:
        import base64
        with open(path, "rb") as f:
            b64 = base64.b64encode(f.read()).decode("ascii")
        r = _http_json(info["url"] + "/embed_image", timeout=60,
                       payload={"image_b64": b64, "path": path})
        vec = r.get("embedding") or r.get("vector")
        if isinstance(vec, list) and vec:
            return [float(x) for x in vec]
    except Exception:
        return None
    return None


def _clip_embed_text_http(text):
    info = clip_probe()
    if not info.get("url") or not (text or "").strip():
        return None
    try:
        r = _http_json(info["url"] + "/embed_text", timeout=30,
                       payload={"text": text})
        vec = r.get("embedding") or r.get("vector")
        if isinstance(vec, list) and vec:
            return [float(x) for x in vec]
    except Exception:
        return None
    return None


def _cosine(a, b):
    if not a or not b or len(a) != len(b):
        return -1.0
    import math
    na = math.sqrt(sum(x * x for x in a)) or 1.0
    nb = math.sqrt(sum(x * x for x in b)) or 1.0
    return sum(x * y for x, y in zip(a, b)) / (na * nb)


def image_embed_status():
    """图像向量索引覆盖率。

    - `embedded` 只统计**当前模型**的行:换模型(SigLIP2 替换 ViT-B-32)后旧向量
      不再参与检索,全表计数会让覆盖率虚高。
    - `missing` 列出取不到画面的素材(文件损坏如 moov atom not found、无封面且
      抽帧失败):这类缺口无法靠重跑 imgembed 解决,必须可见,否则被覆盖率掩盖。
    """
    info = clip_probe()
    model = info.get("model") or ""
    con = _con()
    n = (con.execute("SELECT COUNT(*) c FROM image_embeddings WHERE model=?",
                     (model,)).fetchone()[0] if model else 0)
    con.close()
    ms = [m for m in all_materials() if m.get("kind") in VISUAL_KINDS]
    visuals = len(ms)
    missing = []
    for m in ms:
        path, how = _clip_visual_path(m)
        if not path:
            missing.append({"id": m["id"], "name": m.get("name", ""), "reason": how})
    return {
        "available": bool(info.get("ok")),
        "backend": info.get("backend", ""),
        "model": model,
        "embedded": n,
        "visual_total": visuals,
        "coverage": round(n / visuals, 3) if visuals else 0.0,
        "missing": len(missing),
        "missing_ids": missing[:10],
        "err": info.get("err", ""),
    }


def build_image_embeddings(force=False, limit=0, progress=None):
    """为 videos/images 建 CLIP 图像向量(增量)。无后端 → available=False。"""
    info = clip_probe(refresh=True)
    if not info.get("ok"):
        return {"available": False, "embedded": 0, "skipped": 0, "total": 0,
                "err": info.get("err", "clip_unavailable")}
    model = info.get("model") or "clip"
    ms = [m for m in all_materials() if m.get("kind") in VISUAL_KINDS]
    con = _con()
    con.row_factory = sqlite3.Row
    have = {r["mid"]: (r["model"], r["sig"]) for r in con.execute(
        "SELECT mid, model, sig FROM image_embeddings").fetchall()}
    con.close()
    todo = []
    for m in ms:
        path, how = _clip_visual_path(m)
        if not path:
            continue
        try:
            sig = "%s:%d" % (how, os.path.getsize(path))
        except OSError:
            continue
        if not force and have.get(m["id"]) == (model, sig):
            continue
        todo.append((m["id"], path, sig))
    total = len(ms)
    skipped = total - len(todo)
    if limit:
        todo = todo[:limit]
    done = 0
    failed = 0
    failed_ids = []
    batch = 8
    for i in range(0, len(todo), batch):
        chunk = todo[i:i + batch]
        vecs = _clip_embed_images([p for _, p, _ in chunk])
        con = _con()
        now = datetime.datetime.now().isoformat(timespec="seconds")
        for (mid, path, sig), vec in zip(chunk, vecs):
            if not vec:
                # 失败可见:不写表(下次增量仍会重试),但计数回传便于定位坏图/不支持格式
                failed += 1
                failed_ids.append(mid)
                continue
            con.execute(
                "INSERT OR REPLACE INTO image_embeddings(mid,model,dim,sig,vec,updated_at)"
                " VALUES(?,?,?,?,?,?)",
                (mid, model, len(vec), sig, _vec_to_blob(vec), now),
            )
            done += 1
        con.commit()
        con.close()
        if progress:
            progress(min(i + batch, len(todo)), len(todo))
    log_history("app", "imgembed", "",
                "embedded=%d failed=%d model=%s" % (done, failed, model))
    return {"available": True, "model": model, "total": total,
            "embedded": done, "skipped": skipped, "failed": failed,
            "failed_ids": failed_ids[:20], "pending": len(todo) - done - failed}


def _load_image_vectors(model=None):
    con = _con()
    con.row_factory = sqlite3.Row
    if model:
        rows = con.execute(
            "SELECT mid, vec FROM image_embeddings WHERE model=?", (model,)
        ).fetchall()
    else:
        rows = con.execute("SELECT mid, vec FROM image_embeddings").fetchall()
    con.close()
    return {r["mid"]: _blob_to_vec(r["vec"]) for r in rows}


def search_by_clip_vector(qv, *, limit=20, skip_id="", min_score=0.15):
    """给定查询向量,在 image_embeddings 里余弦召回。"""
    if not qv:
        return []
    info = clip_probe()
    model = info.get("model") or None
    store = _load_image_vectors(model if info.get("backend") == "local" else None)
    scored = []
    for mid, iv in store.items():
        if skip_id and mid == skip_id:
            continue
        s = _cosine(qv, iv)
        if s < min_score:
            continue
        m = get_material(mid) or {}
        scored.append({"id": mid, "name": m.get("name", ""),
                       "kind": m.get("kind", ""), "score": round(s, 4)})
    scored.sort(key=lambda x: -x["score"])
    return scored[:limit]


def search_by_text_image(text, *, limit=20, min_score=None):
    """以文搜图(CLIP 共空间)。无后端/无索引 → status unavailable/empty。
    min_score 默认按模型自适应(SigLIP2 余弦分布整体压低,0.15 会把相关命中全滤没,
    实测 2026-10-10:鸡翅查询 top 0.13-0.15,无关 0.089);显式传值仍优先。"""
    if min_score is None:
        min_score = max(0.05, _clip_text_floor() - 0.03)
    text = (text or "").strip()
    if not text:
        return {"status": "error", "mode": "clip-text", "matches": [],
                "error": "empty_query"}
    info = clip_probe()
    if not info.get("ok"):
        return {"status": "unavailable", "mode": "clip-text", "clip": info,
                "matches": [], "hint": "需 SP venv open_clip + 权重,或 VITUAL_CLIP_URL"}
    st = image_embed_status()
    if st["embedded"] <= 0:
        return {"status": "empty_index", "mode": "clip-text", "matches": [],
                "hint": "先 python cli.py imgembed 建图像索引"}
    vecs = _clip_embed_texts([text])
    if not vecs or not vecs[0]:
        return {"status": "error", "mode": "clip-text", "matches": [],
                "error": "embed_failed"}
    hits = search_by_clip_vector(vecs[0], limit=limit, min_score=min_score)
    # 通道 B:视频多帧 CLIP。若已建帧索引,再按各帧最大值召回并合并(取更优分)。
    fhits = search_by_clip_frame_vector(vecs[0], limit=limit, min_score=min_score)
    merged = {h["id"]: h for h in hits}
    for h in fhits:
        if h["id"] not in merged or h["score"] > merged[h["id"]]["score"]:
            merged[h["id"]] = h
    merged = sorted(merged.values(), key=lambda x: -x["score"])[:limit]
    return {"status": "ok", "mode": "clip-text", "matches": merged,
            "total": len(merged), "model": info.get("model", "")}


def _extract_frames(m, n=5):
    """为素材抽帧返回 [(path, t), ...]。图片返回源文件本身;视频用 ffmpeg 抽 n 帧到
    INDEX_DIR/_clip_frames/。复用 OCR/visual 同款抽帧逻辑。"""
    mid = m["id"]
    out_dir = os.path.join(INDEX_DIR, "_clip_frames")
    os.makedirs(out_dir, exist_ok=True)
    src = _abs_source(m) or ""
    if not src or not os.path.exists(src):
        return []
    if m.get("kind") == "images":
        return [(src, None)]
    exe = ffmpeg_path()
    if not exe:
        return []
    dur = _probe_duration(src)
    n = max(1, min(int(n or 5), 10))
    if dur > 0.5:
        stamps = [round(dur * f, 2) for f in (0.1, 0.3, 0.5, 0.7, 0.9)][:n]
    else:
        stamps = [0.0]
    flags = 0x08000000 if os.name == "nt" else 0
    out = []
    for i, t in enumerate(stamps):
        dst = os.path.join(out_dir, f"{mid}_{i}.jpg")
        if not (os.path.isfile(dst) and os.path.getsize(dst) > 0):
            _grab_frame(exe, src, t, dst, "scale=224:-2", flags)
        if os.path.isfile(dst) and os.path.getsize(dst) > 0:
            out.append((dst, t))
    if not out:
        for i, t in enumerate((0.5, 1.0, 2.0)):
            dst = os.path.join(out_dir, f"{mid}_fb{i}.jpg")
            if _grab_frame(exe, src, t, dst, "scale=224:-2", flags):
                out.append((dst, t))
                break
    return out


def build_clip_frame_embeddings(frames=5, force=False, limit=0, progress=None, kinds=None):
    """通道 B:为 videos/images 建多帧 CLIP 向量(增量)。无后端 → available=False。
    与原 image_embeddings(单图)分表,互不影响;CLIP 文本搜帧能力由 search_by_text_image 自动启用。"""
    _ensure_frame_table()
    info = clip_probe(refresh=True)
    if not info.get("ok"):
        return {"available": False, "embedded": 0, "skipped": 0, "total": 0,
                "err": info.get("err", "clip_unavailable")}
    model = info.get("model") or "clip"
    want = set(kinds) if kinds else set(VISUAL_KINDS)
    ms = [m for m in all_materials() if m.get("kind") in want]
    con = _con()
    con.row_factory = sqlite3.Row
    have = {(r["mid"], r["idx"]): (r["model"], r["sig"]) for r in con.execute(
        "SELECT mid, idx, model, sig FROM clip_frame_embeddings").fetchall()}
    con.close()
    todo = []  # (mid, [(path,t)...])
    for m in ms:
        frames_paths = _extract_frames(m, frames)
        if not frames_paths:
            continue
        # sig 用首帧大小+帧数做粗粒度失效判断(重建成本可接受,真变化会重算)
        try:
            sig = "%s:%d:%d" % (model, len(frames_paths),
                                os.path.getsize(frames_paths[0][0]))
        except OSError:
            continue
        key0 = (m["id"], 0)
        if not force and have.get(key0) == (model, sig) and len(have) >= len(ms):
            continue
        todo.append((m["id"], frames_paths, sig))
    total = len(ms)
    skipped = total - len(todo)
    if limit:
        todo = todo[:limit]
    done = 0
    for mid, fps, sig in todo:
        paths = [p for p, _ in fps]
        vecs = _clip_embed_images(paths)
        con = _con()
        now = datetime.datetime.now().isoformat(timespec="seconds")
        for idx, (vec, (p, t)) in enumerate(zip(vecs, fps)):
            if not vec:
                continue
            con.execute(
                "INSERT OR REPLACE INTO clip_frame_embeddings"
                "(mid,idx,model,dim,sig,vec,updated_at) VALUES(?,?,?,?,?,?,?)",
                (mid, idx, model, len(vec), sig, _vec_to_blob(vec), now),
            )
            done += 1
        con.commit()
        con.close()
        if progress:
            progress(done, len(todo))
    log_history("app", "clipframe", "", "embedded=%d model=%s" % (done, model))
    return {"available": True, "model": model, "total": total,
            "embedded": done, "skipped": skipped, "pending": len(todo) - done}


def _ensure_frame_table():
    """确保帧级 CLIP 表存在(应对「库早于本表创建」的长驻进程;CREATE IF NOT EXISTS 幂等)。"""
    con = _con()
    con.execute(
        """CREATE TABLE IF NOT EXISTS clip_frame_embeddings(
            mid TEXT, idx INTEGER, model TEXT, dim INTEGER,
            sig TEXT, vec BLOB, updated_at TEXT,
            PRIMARY KEY (mid, idx))"""
    )
    con.close()


def _load_frame_vectors(model=None):
    try:
        _ensure_frame_table()
    except Exception:
        return {}
    con = _con()
    con.row_factory = sqlite3.Row
    if model:
        rows = con.execute(
            "SELECT mid, vec FROM clip_frame_embeddings WHERE model=?", (model,)
        ).fetchall()
    else:
        rows = con.execute("SELECT mid, vec FROM clip_frame_embeddings").fetchall()
    con.close()
    d = {}
    for r in rows:
        d.setdefault(r["mid"], []).append(_blob_to_vec(r["vec"]))
    return d


def search_by_clip_frame_vector(qv, *, limit=20, skip_id="", min_score=0.15):
    """通道 B:给定查询向量,在 clip_frame_embeddings 里按各帧最大值召回(任一帧相似即命中)。"""
    if not qv:
        return []
    info = clip_probe()
    model = info.get("model") or None
    store = _load_frame_vectors(model if info.get("backend") == "local" else None)
    scored = []
    for mid, vecs in store.items():
        if skip_id and mid == skip_id:
            continue
        best = max((_cosine(qv, v) for v in vecs), default=-1.0)
        if best < min_score:
            continue
        m = get_material(mid) or {}
        scored.append({"id": mid, "name": m.get("name", ""),
                       "kind": m.get("kind", ""), "score": round(best, 4)})
    scored.sort(key=lambda x: -x["score"])
    return scored[:limit]


def search_by_image(query, *, max_dist=10, limit=20, mode="auto"):
    """以图搜图。

    mode:
      auto  — 有 CLIP 索引则 clip,否则 phash
      phash — dHash 汉明近邻
      clip  — CLIP 向量;无后端/无索引 → unavailable/empty_index
    """
    mode = (mode or "auto").strip().lower()
    try:
        max_dist = int(max_dist)
        limit = int(limit) or 20
    except (TypeError, ValueError):
        max_dist, limit = 10, 20

    st = image_embed_status()  # 一次探测,auto/clip/phash 三路径共用(去冗余)
    want_clip = mode == "clip"
    if mode == "auto":
        want_clip = bool(st.get("available") and st.get("embedded", 0) > 0)

    if want_clip or mode == "clip":
        info = clip_probe()
        if not info.get("ok"):
            if mode == "clip":
                return {"status": "unavailable", "mode": "clip", "clip": info,
                        "matches": [],
                        "hint": "本地 open_clip 权重未就绪且无 VITUAL_CLIP_URL;"
                                "可改 mode=phash,或下载权重到 models/clip"}
            want_clip = False
        else:
            if st["embedded"] <= 0 and mode == "clip":
                return {"status": "empty_index", "mode": "clip", "matches": [],
                        "hint": "先 python cli.py imgembed"}
            if st["embedded"] > 0:
                # 解析查询为可嵌图路径
                path, skip_id = "", ""
                m = get_material((query or "").strip())
                if m:
                    skip_id = m["id"]
                    path, _ = _clip_visual_path(m)
                else:
                    cand = os.path.abspath((query or "").strip())
                    if os.path.isfile(cand) and external_path_allowed(cand):
                        path = cand
                if not path:
                    if mode == "clip":
                        return {"status": "error", "mode": "clip", "matches": [],
                                "error": "no_visual_for_query"}
                    want_clip = False
                else:
                    vecs = _clip_embed_images([path])
                    if not vecs or not vecs[0]:
                        if mode == "clip":
                            return {"status": "error", "mode": "clip",
                                    "matches": [], "error": "embed_failed"}
                        want_clip = False
                    else:
                        hits = search_by_clip_vector(
                            vecs[0], limit=limit, skip_id=skip_id)
                        return {"status": "ok", "mode": "clip",
                                "matches": hits, "total": len(hits),
                                "model": info.get("model", ""),
                                "id": skip_id or "", "path": path}

    bits, meta = _resolve_image_query(query)
    if bits is None:
        return {"status": "error", "mode": "phash", "matches": [], **meta}
    skip_id = meta.get("id") or ""
    hits, total = [], 0
    for oid, other in _load_all_phashes():
        if skip_id and oid == skip_id:
            continue
        total += 1
        d = hamming(bits, other)
        if d <= max_dist:
            m = get_material(oid) or {}
            hits.append({"id": oid, "name": m.get("name", ""),
                         "kind": m.get("kind", ""), "dist": d})
    hits.sort(key=lambda x: x["dist"])
    out = {"status": "ok", "mode": "phash", "matches": hits[:limit],
           "total": total, "max_dist": max_dist,
           "clip_ready": bool(clip_probe().get("ok")),
           "clip_embedded": st.get("embedded", 0),
           }
    for k in ("source", "id", "path"):
        if k in meta:
            out[k] = meta[k]
    return out


# ---------- 事件驱动自动处理链(封面→OCR→镜头索引→pHash→自动打标→语义索引) ----------
def pending_processing(mid, m=None):
    """返回该素材还缺哪些自动处理步骤(True=缺)。

    判断依据:thumb 看 thumb_path(mid) 的 jpg 是否存在且非空;
    ocr/visual/shots/phash 看各自 sidecar 是否已落盘。
    visual 必须计入缺项:否则入库钩子只补封面/OCR/镜头,画面描述永远不会补
    (实库 16 条视频里 10 条因此没有 index/visual)。
    非 videos/images 素材不需要画面类派生数据 → 全 False。
    物理 clip(role:clip):镜头索引挂在母版上,shots 永不标缺。
    images:不需要 shots(场景检测只对视频)。

    m 可选:批量调用时传入已载入的素材 dict,避免每条再查一次库(N+1)。"""
    if m is None:
        m = get_material(mid)
    if not m or m.get("kind") not in VISUAL_KINDS:
        return {"thumb": False, "ocr": False, "visual": False, "shots": False, "phash": False}
    tp = thumb_path(mid)
    op, vp, sp, pp = (ocr_sidecar_path(mid), visual_sidecar_path(mid),
                      shot_index_path(mid), phash_path(mid))
    kind = m.get("kind")
    # 图片本身可当封面;有文件即不缺 thumb
    if kind == "images":
        src = _material_abs_path(m)
        need_thumb = not (src and os.path.isfile(src))
    else:
        need_thumb = not (tp and os.path.exists(tp) and os.path.getsize(tp) > 0)
    need_shots = kind in ("videos",) and not is_role_clip(m)
    return {
        "thumb": need_thumb,
        "ocr": not (op and os.path.isfile(op)),
        "visual": not (vp and os.path.isfile(vp) and os.path.getsize(vp) > 0),
        "shots": need_shots and not (sp and os.path.isfile(sp)),
        "phash": not (pp and os.path.isfile(pp)),
    }


def pending_map(ms=None):
    """{id: {thumb,ocr,visual,shots,phash}} — 仅有缺项的素材(面板「理解中」徽章)。

    ms 可选:传入已载入列表,批量扫描不再逐条 get_material(N+1 → 0 次额外查询);
    auto 链后台跑完后前端下次 load 即清零。"""
    out = {}
    for m in (all_materials() if ms is None else ms):
        if m.get("kind") not in VISUAL_KINDS:
            continue
        pd = pending_processing(m["id"], m)
        if any(pd.values()):
            out[m["id"]] = pd
    return out


# ---------- 技术元数据(Technical Metadata) ----------
# 最佳实践依据:**Cloudinary MAM 2026**「技术元数据」、**Adobe AEM**「技术类元数据」
# (与描述性/管理性并列的三类之一)——时长/分辨率/编码/帧率/采样率等是媒体资产的
# 一等公民元数据,用于筛选(找 4K / h264 / 长片)与分发合规。
# 与 OCR/镜头/pHash 一致:属**派生数据**,只落 sidecar `index/tech/<id>.json`,可随时重建;
# 刻意**不写进 DB description**(该列参与主排序,写入派生文本会稀释排序,见 OCR 与命名两次教训)。
TECH_KINDS = ("videos", "audio", "images")


def tech_path(mid):
    """技术元数据 sidecar 路径 `index/tech/<id>.json`;mid 为空返回 None。"""
    if not mid:
        return None
    return os.path.join(TECH_DIR, str(mid) + ".json")


def read_tech(mid):
    """读取技术元数据;无/损坏返回 {}。"""
    p = tech_path(mid)
    if not p or not os.path.isfile(p):
        return {}
    try:
        with open(p, "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except Exception:
        return {}


def _probe_media(path):
    """ffprobe 采集技术元数据(纯读)。无 ffprobe / 探测失败返回 {}。"""
    exe = _ffprobe_path()
    if not exe:
        return {}
    flags = 0x08000000 if os.name == "nt" else 0
    try:
        p = _run_ffmpeg_safe(
            [exe, "-v", "error", "-show_entries",
             "format=duration,format_name,bit_rate:"
             "stream=codec_type,codec_name,width,height,r_frame_rate,sample_rate,channels",
             "-of", "json", path],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=30, creationflags=flags)
        data = json.loads((p.stdout or b"{}").decode("utf-8", "ignore") or "{}")
    except Exception:
        return {}
    out = {}
    fmt = data.get("format") or {}
    try:
        d = round(float(fmt.get("duration") or 0), 3)
        if d:
            out["duration"] = d
    except Exception:
        pass
    if fmt.get("format_name"):
        out["format"] = fmt["format_name"]
    try:
        br = int(float(fmt.get("bit_rate") or 0))
        if br:
            out["bit_rate"] = br
    except Exception:
        pass
    for s in (data.get("streams") or []):
        ct = s.get("codec_type")
        if ct == "video" and "width" not in out:
            if s.get("codec_name"):
                out["codec"] = s["codec_name"]
            try:
                w = int(s.get("width") or 0)
                h = int(s.get("height") or 0)
                if w and h:
                    out["width"], out["height"] = w, h
            except Exception:
                pass
            try:
                num, den = (s.get("r_frame_rate") or "0/1").split("/")
                fps = round(float(num) / float(den), 3)
                if fps:
                    out["fps"] = fps
            except Exception:
                pass
        elif ct == "audio" and "sample_rate" not in out:
            if not out.get("codec") and s.get("codec_name"):
                out["codec"] = s["codec_name"]
            try:
                sr = int(s.get("sample_rate") or 0)
                ch = int(s.get("channels") or 0)
                if sr:
                    out["sample_rate"] = sr
                if ch:
                    out["channels"] = ch
            except Exception:
                pass
    return {k: v for k, v in out.items() if v not in (0, "", None)}


def tech_material(mid, force=False):
    """采集单条素材的技术元数据 → sidecar。幂等(已有且未 force → cached)。"""
    m = get_material(mid)
    if not m:
        return {"id": mid, "status": "error", "reason": "not_found"}
    if m.get("kind") not in TECH_KINDS:
        return {"id": mid, "status": "skipped", "reason": "kind_not_media"}
    p = tech_path(mid)
    if p and os.path.isfile(p) and not force:
        return {"id": mid, "status": "cached", "tech": read_tech(mid)}
    src = _material_abs_path(m)
    if not src or not os.path.isfile(src):
        return {"id": mid, "status": "error", "reason": "missing_source"}
    t = _probe_media(src)
    if not t:
        return {"id": mid, "status": "skipped", "reason": "no_ffprobe_or_empty"}
    t["id"] = mid
    t["kind"] = m.get("kind")
    t["probed_at"] = datetime.datetime.now().isoformat(timespec="seconds")
    os.makedirs(TECH_DIR, exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(t, f, ensure_ascii=False)
    log_history("app", "tech", mid, "w=%s h=%s dur=%s" % (t.get("width"), t.get("height"),
                                                          t.get("duration")))
    return {"id": mid, "status": "ok", "tech": t}


def tech_all(limit=0, force=False):
    """批量采集技术元数据。返回 {"scanned","ok","cached","skipped","error"} 计数。"""
    ms = [m for m in all_materials() if m.get("kind") in TECH_KINDS]
    if limit and limit > 0:
        ms = ms[:limit]
    st = {"scanned": len(ms), "ok": 0, "cached": 0, "skipped": 0, "error": 0}
    for m in ms:
        r = tech_material(m.get("id", ""), force=force)
        k = r.get("status", "error")
        st[k] = st.get(k, 0) + 1
    return st


def tech_stats():
    """技术元数据聚合(治理/筛选用):分辨率、编码、总时长分布。只读 sidecar。"""
    from collections import Counter
    res, codec, total_dur, n = Counter(), Counter(), 0.0, 0
    for m in all_materials():
        if m.get("kind") not in TECH_KINDS:
            continue
        t = read_tech(m.get("id", ""))
        if not t:
            continue
        n += 1
        if t.get("width") and t.get("height"):
            res["%sx%s" % (t["width"], t["height"])] += 1
        if t.get("codec"):
            codec[t["codec"]] += 1
        total_dur += float(t.get("duration") or 0)
    return {"with_tech": n, "total_duration": round(total_dur, 1),
            "resolutions": res.most_common(10), "codecs": codec.most_common(10)}


def describe_material(mid, dry_run=False, only_missing=True, with_stage=True):
    """按「摄入即应用描述性元数据」(Adobe AEM)为素材生成**确定性**描述。

    刻意只用三类信息,**绝不引入泛化类目词**(视频/图/文档/成品/处理结果…):
      ① 具体处理阶段词(去台标/去马赛克/去硬字幕…)——与显示名同一套受控映射,口径一致;
         这些词本就已在该素材的 name 里,写进 description 只会**加固**正确匹配。
      ② 技术事实(1920x1080 / h264 / 12.5s / 16000Hz)——数字与拉丁字符,几乎不与中文查询碰撞。
      ③ 项目与来源(job:xxxx / from 原名)——latin,便于按项目归组。
    这是吸收两次教训后的写法:泛化词一旦进入参与排序的字段(name 3.0 / description 1.5)
    会与通用查询词大面积碰撞、稀释排序(见 OCR 稀释与命名规范化两次实测)。

    only_missing=True 时只补空描述,绝不覆盖人工/上游已有的描述。
    """
    import naming
    m = get_material(mid)
    if not m:
        return None
    cur = (m.get("description") or "").strip()
    if only_missing and cur:
        return cur
    src_name = (m.get("orig_name") or "").strip() or (m.get("name") or "")
    st = naming.stage_zh(src_name, m.get("kind", ""), m.get("tags", ""))
    tags = m.get("tags") or ""
    job = ""
    for t in tags.split(","):
        t = t.strip()
        if t.startswith("job:") or t.startswith("parent:"):
            job = t.split(":", 1)[1].strip()
            break
    t = read_tech(mid) if (m.get("kind") or "") in TECH_KINDS else {}
    parts = []
    # with_stage=False:只写技术事实/项目(数字+拉丁),不重复中文阶段词。
    # 实测中文阶段词进 description 会让 r20 0.77→0.76(门禁 FAIL)——它们在 name 里已
    # 以 3.0 权重命中,再以 1.5 权重重复计入会改变相对排序、把 GT 项挤出前 20。
    if st and with_stage:
        parts.append(st)
    facts = []
    if t.get("width") and t.get("height"):
        facts.append("%dx%d" % (t["width"], t["height"]))
    if t.get("codec"):
        facts.append(str(t["codec"]))
    if t.get("duration"):
        facts.append("%ss" % t["duration"])
    if t.get("sample_rate"):
        facts.append("%dHz" % int(t["sample_rate"]))
    if facts:
        parts.append(" ".join(facts))
    if job:
        parts.append("job:%s" % job)
    desc = " · ".join(parts)
    if not desc:
        return cur
    if not dry_run and desc != cur:
        _update_material(mid, description=desc)
        log_history("app", "describe", mid, desc[:80])
    return desc


def describe_all(dry_run=True, only_missing=True, limit=0, with_stage=True):
    """批量补描述性元数据。返回 {"scanned","filled","skipped","ids"}。默认 dry_run。"""
    ms = all_materials()
    filled, ids = 0, []
    for m in ms:
        cur = (m.get("description") or "").strip()
        if only_missing and cur:
            continue
        new = describe_material(m.get("id", ""), dry_run=dry_run,
                                only_missing=only_missing, with_stage=with_stage)
        if new and new != cur:
            filled += 1
            ids.append(m.get("id", ""))
        if limit and filled >= limit:
            break
    return {"scanned": len(ms), "filled": filled, "ids": ids, "dry_run": dry_run}


def auto_process_material(mid, ocr=True, shots=True, phash=True, autotag=False, tech=True,
                          describe=True, visual=True):
    """对单条素材按需依序执行自动处理链:make_thumb → tech_material → describe_material →
    ocr_material → visual_material → build_shot_index → phash_material(autotag=True 再追加 auto_tag_material)。

    describe 刻意排在 tech 之后(描述要用技术事实),且默认 `with_stage=False`
    (实测中文阶段词进 description 会让 r20 掉出容差,见 describe_material 注释)。

    每步独立 try/except 包裹:单项失败记 error 但不中断后续步骤;
    各步骤自身幂等(已处理过 → cached/skip),重复跑无害。
    返回 {"id", "steps": {步名: 结果 dict}, "ok", "total"},
    并 log_history("app","auto_process",mid,"ok=N/M")。"""
    steps = {}
    total = okn = 0

    def _attempt(name, fn):
        nonlocal total, okn
        total += 1
        try:
            r = fn()
        except Exception as e:               # 单项失败不中断整链
            r = {"status": "error", "reason": f"{type(e).__name__}: {e}"}
        steps[name] = r
        if isinstance(r, dict) and r.get("status") in ("ok", "cached"):
            okn += 1

    def _thumb():
        p = make_thumb(mid)
        # make_thumb 返回路径或 None(非视频/无 ffmpeg/失败均有 .fail 标记防重试)
        return {"status": "ok", "path": p} if p else {"status": "skip", "reason": "no_thumb"}

    _attempt("thumb", _thumb)
    if tech:
        _attempt("tech", lambda: tech_material(mid))
    if describe:
        _attempt("describe", lambda: describe_material(mid, with_stage=False))
    if ocr:
        _attempt("ocr", lambda: ocr_material(mid))
    if visual:
        _attempt("visual", lambda: visual_material(mid))
    # 物理 clip / 图片 不建镜头表(逻辑片段只在母版 videos shots)
    m0 = get_material(mid) or {}
    run_shots = (
        shots
        and m0.get("kind") in ("videos",)
        and not is_role_clip(m0)
    )
    if run_shots:
        _attempt("shots", lambda: build_shot_index(mid))
    if phash:
        _attempt("phash", lambda: phash_material(mid))
    # 步骤 1:镜头之后把同 job 的一条源语字幕挂到母版/音轨(只挂一条,避免全部语种冲散向量)
    if m0.get("kind") in ("videos", "audio"):
        try:
            r = attach_job_transcripts(mids=[mid])
            steps["asr"] = {"status": "ok" if r.get("attached") else "skipped",
                            "attached": r.get("attached", 0)}
        except Exception as e:              # noqa: BLE001
            steps["asr"] = {"status": "error", "reason": f"{type(e).__name__}: {e}"}
    if autotag:
        m = get_material(mid)
        if m:                                # 无 chat 模型时 auto_tag_material 自动 skipped
            _attempt("autotag", lambda: auto_tag_material(m))
    # 步骤 1/4/7/12:把逐步骤状态、字幕挂接语种、理解记录落盘(派生数据,可重建)
    try:
        write_run_record(mid, steps=steps)
    except Exception:                       # noqa: BLE001
        pass
    try:
        write_understand_record(mid)
    except Exception:                       # noqa: BLE001
        pass
    log_history("app", "auto_process", mid, f"ok={okn}/{total}")
    return {"id": mid, "steps": steps, "ok": okn, "total": total}


# ---------- 内容形式/题材/用途 自动分类回填 ----------
def _ollama_text(prompt, model=None, timeout=120):
    """纯文本生成(无图):调用 ollama /api/generate。无模型/失败返回空串。"""
    names = chat_models()
    if not names:
        return ""
    model = model or names[0]
    try:
        r = _http_json(_embed_url() + "/api/generate", timeout=timeout,
                       payload={"model": model, "prompt": prompt, "stream": False, "temperature": 0.2})
        return (r.get("response") or "").strip()
    except Exception:
        return ""


# 合法 form id 全集(组 / 子类 / 叶子),用于校验 LLM 输出
_ALL_FORM_IDS = set(FORM_GROUP_LABELS) | set(FORM_SUBGROUP_LABELS) | {i for i, _ in FORM_OPTIONS}


def classify_material(mid, force=False, dry=False, model=None):
    """用已生成的画面 sidecar + OCR + 名称,让本地 VLM/LLM 把素材归到受控分类法,
    回填 form / topics / usage 三个结构化字段(绝不改 tags,系统标签安全)。
    无视觉 sidecar 时退化为仅依据名称/标签/OCR 的弱分类。返回结果 dict。"""
    m = get_material(mid)
    if not m:
        return {"id": mid, "status": "not_found"}
    # 非画面素材(流水线派生的 docs/subs/audio/notes 等)不参与内容分类:VLM 只能从文件名猜,
    # 产出纯噪声——实测 73 条 docs(metrics/dehardsub_meta/pack_manifest 等 JSON)被 100%
    # 打成「课程/知识」。内容形式/题材/用途只对真实画面内容有意义,故整体跳过。
    if m.get("kind") not in VISUAL_KINDS:
        return {"id": mid, "status": "skip_nonvisual", "kind": m.get("kind")}
    cur_form = (m.get("form") or "").strip()
    if cur_form and not force:
        return {"id": mid, "status": "skip", "form": cur_form}
    # 已人工/上游填过的 topics/usage 默认保留(零回归),除非 --force 覆盖
    cur_topics = (m.get("topics") or "").strip()
    cur_usage = (m.get("usage") or "").strip()
    # 1) 证据收集
    name = m.get("name", "") or ""
    kind = m.get("kind", "") or ""
    tags = m.get("tags", "") or ""
    zh_desc = zh_tags = ""
    sc = visual_sidecar_path(mid)
    if sc and os.path.isfile(sc):
        try:
            with open(sc, encoding="utf-8", errors="ignore") as f:
                d = _parse_visual_sidecar(f.read())
            zh_desc = d.get("zh_desc", "")
            zh_tags = d.get("zh_tags", "")
        except OSError:
            pass
    ocr = ""
    op = ocr_sidecar_path(mid)
    if op and os.path.isfile(op):
        try:
            with open(op, encoding="utf-8", errors="ignore") as f:
                ocr = f.read()[:600]
        except OSError:
            pass
    # 2) 受控词表约束(只给合法 id,降低幻觉)
    # 内容形式(form)仅对视频/图片类有意义;docs/subs/audio 等非画面素材不填 form(避免污染形式 facet)
    is_visual = m.get("kind") in VISUAL_KINDS
    form_opts = "; ".join(f"{i}={lbl}" for i, lbl in FORM_OPTIONS)
    topic_opts = "; ".join(f"{g}: {', '.join(leaves)}" for g, leaves in TOPIC_TAXONOMY.items())
    usage_opts = ", ".join(USAGES)
    form_part = (
        f"内容形式(form,从下面对照表选 1 个 id,无把握留空):\n{form_opts}\n"
        if is_visual else
        "内容形式(form): 此素材非视频/图片,form 固定为空。\n"
    )
    prompt = (
        "你是多媒体素材库分类器。依据素材信息,从受控词表里选出最贴切的分类。\n"
        f"名称: {name}\n类型: {kind}\n已有标签: {tags}\n"
        f"画面中文描述: {zh_desc}\n画面中文标签: {zh_tags}\nOCR文本: {ocr}\n\n"
        f"{form_part}"
        f"题材(topics,0~3 个叶子原文,无把握留空数组):\n{topic_opts}\n"
        f"用途(usage,0~3 个,可选值: {usage_opts}):\n\n"
        "只输出一行 JSON,不要解释、不要 markdown 围栏:\n"
        '{"form":"<id或空>","topics":["<题材叶子>"],"usage":["<用途>"]}'
    )
    raw = _ollama_text(prompt, model=model)
    obj = _safe_json(raw) if raw else None
    form, topics, usage = "", [], []
    if isinstance(obj, dict):
        if is_visual:
            fv = (obj.get("form") or "").strip()
            if fv in _ALL_FORM_IDS:
                form = fv
        tv = obj.get("topics") or []
        if isinstance(tv, list):
            topics = [t for t in tv if t in TOPICS][:3]
        uv = obj.get("usage") or obj.get("usages") or []
        if isinstance(uv, list):
            usage = [u for u in uv if u in USAGES][:3]
    res = {"id": mid, "status": "ok", "form": form, "topics": topics, "usage": usage,
           "is_visual": is_visual, "raw": (raw[:200] if raw else "")}
    if dry:
        return res
    fields = {}
    if is_visual and form:
        fields["form"] = form
    if topics and (not cur_topics or force):
        fields["topics"] = ",".join(topics)
    if usage and (not cur_usage or force):
        fields["usage"] = ",".join(usage)
    if fields:
        _update_material(mid, **fields)
        log_history("app", "classify", mid, f"form={form} topics={topics} usage={usage}")
        res["status"] = "written"
    else:
        res["status"] = "empty"
    return res


def classify_all(limit=0, force=False, dry=False, model=None):
    """批量回填分类。建议先 `cli.py visual --all` 生成画面 sidecar 再跑本命令。
    只处理 VISUAL_KINDS 素材(见 classify_material 的 skip_nonvisual)。"""
    ms = all_materials()
    if limit:
        ms = ms[:limit]
    return [classify_material(m["id"], force=force, dry=dry, model=model) for m in ms]


def classify_clear_nonvisual():
    """清除非视觉类素材上的自动分类残留(docs/subs/audio 等流水线产物不该有 form/topics/usage)。
    仅清空这三列、绝不动 tags(系统标签安全)。返回清理条数。"""
    n = 0
    for m in all_materials():
        if m.get("kind") in VISUAL_KINDS:
            continue
        fields = {col: "" for col in ("form", "topics", "usage") if (m.get(col) or "").strip()}
        if fields:
            _update_material(m["id"], **fields)
            log_history("app", "classify_clear", m["id"], "cleared non-visual auto-classify")
            n += 1
    return n


def auto_process_all(limit=0, autotag=False):
    """批处理:找出所有还有缺项的 videos/images 素材,逐条跑 auto_process_material,
    最后调一次 build_embeddings()(增量:只补新素材/文本有变化的向量)。
    limit>0 时只处理前 limit 条。返回 {"processed", "results", "embed"}。"""
    ms = [m for m in all_materials()
          if m.get("kind") in VISUAL_KINDS
          and any(pending_processing(m["id"]).values())]
    if limit:
        ms = ms[:limit]
    results = [auto_process_material(m["id"], autotag=autotag) for m in ms]
    emb = build_embeddings()                 # 增量语义索引;无 ollama 时自动 available=False
    return {"processed": len(results), "results": results, "embed": emb}


def thumbs_status():
    """封面能力状态:ffmpeg 是否可用 + 已缓存数量 + 抽帧失败数。"""
    n = fail = 0
    if os.path.isdir(THUMBS):
        for f in os.listdir(THUMBS):
            if f.endswith(".jpg.fail"):
                fail += 1
            elif f.endswith(".jpg"):
                n += 1
    exe = ffmpeg_path()
    return {"ffmpeg": bool(exe), "exe": os.path.basename(exe) if exe else "",
            "cached": n, "failed": fail, "dir": os.path.relpath(THUMBS, HUB)}


def purge_thumbs():
    """清空封面缓存与失败标记(派生数据,删除无副作用)。返回清理数量。"""
    n = 0
    if os.path.isdir(THUMBS):
        for f in os.listdir(THUMBS):
            p = os.path.join(THUMBS, f)
            if os.path.isfile(p):
                try:
                    os.remove(p)
                    n += 1
                except OSError:
                    pass
    return n


def missing_thumbnail_ids(skip_failed=True):
    """列出「还没有封面」的视频素材 id(供批量生成)。
    skip_failed=True 时跳过已知损坏(有 .fail 标记)的,避免每次批量都白跑。"""
    out = []
    for m in all_materials():
        if m["kind"] != "images" and m["kind"] not in VIDEO_LIKE_KINDS:
            continue
        p = thumb_path(m["id"])
        if os.path.exists(p) and os.path.getsize(p) > 0:
            continue
        if skip_failed and os.path.exists(p + ".fail"):
            continue
        out.append(m["id"])
    return out


def list_missing_covers(kind="", skip_failed=True, limit=50):
    """无封面的 videos 清单(Agent/MCP 只读技能用)。静音画面= videos + has_audio:0。
    kind 可滤 `videos`;空=全部 videos。返回 [{id,kind,name,tags},...]。"""
    want = {kind} if kind in VIDEO_LIKE_KINDS else set(VIDEO_LIKE_KINDS)
    ids = set(missing_thumbnail_ids(skip_failed=skip_failed))
    out = []
    for m in all_materials():
        if m["id"] not in ids or m.get("kind") not in want:
            continue
        out.append({
            "id": m["id"], "kind": m.get("kind", ""), "name": m.get("name", ""),
            "tags": m.get("tags", ""),
        })
        if limit and len(out) >= limit:
            break
    return out


def job_checkup(job_id):
    """某 subtitle_pipeline job 的资产体检(只读,确定性,零幻觉)。

    看 kinds 是否齐(videos(含静音 has_audio:0)/audio/docs(type:subs))、封面/镜头缺项、asr 音轨标签、
    失效外部引用;并汇总 master/clip/组件关系(方案 A)。
    Agent Prompt「job 体检」与 MCP tool 共用。
    """
    jid = (job_id or "").strip()
    if not jid:
        return {"ok": False, "error": "job_id required"}
    tag = jid if jid.startswith("job:") else ("job:" + jid)
    rows = search("", tag=tag, limit=500) or []
    # 兼容 tag 里只有裸 job id 的旧数据
    if not rows and not jid.startswith("job:"):
        rows = [m for m in all_materials()
                if ("job:" + jid) in (m.get("tags") or "")
                or jid in (m.get("tags") or "").split(",")]
    kinds = {}
    missing_thumbs, missing_shots = [], []
    asr_ids, broken_ids = [], []
    master_ids, clip_ids, component_ids = [], [], []
    clips_missing_parent = []
    for m in rows:
        k = m.get("kind") or "?"
        kinds[k] = kinds.get(k, 0) + 1
        tags = _material_tag_set(m)
        if is_role_master(tags) or (
            k == "videos" and "role:clip" not in tags and "type:clip" not in tags
        ):
            if m["id"] not in master_ids:
                master_ids.append(m["id"])
        if is_role_clip(tags) or "type:clip" in tags:
            clip_ids.append(m["id"])
            if not any(t.startswith("parent:") for t in tags):
                clips_missing_parent.append(m["id"])
        if "role:silent-picture" in tags or "role:audio-stem" in tags or "demux" in tags:
            component_ids.append(m["id"])
        if k in VIDEO_LIKE_KINDS:
            tp = thumb_path(m["id"])
            if not (os.path.exists(tp) and os.path.getsize(tp) > 0):
                if not os.path.exists(tp + ".fail"):
                    missing_thumbs.append(m["id"])
            # 镜头挂母版:物理 clip / demux silent 不要求 shots
            if (
                not is_role_clip(tags)
                and "type:clip" not in tags
                and k == "videos"
                and get_shots(m["id"]) is None
            ):
                missing_shots.append(m["id"])
        if k == "audio" and ("asr" in tags or "16k" in (m.get("name") or "").lower()):
            asr_ids.append(m["id"])
        if m.get("location") == "external":
            ep = m.get("external_path") or ""
            if ep and not os.path.isfile(ep):
                broken_ids.append(m["id"])
    ok = (
        bool(rows)
        and not broken_ids
        and kinds.get("videos", 0) > 0
    )
    # 步骤 7:分发就绪——源文件打不开、有声母版无源语挂接都写进说明(但不把整任务判死)
    channel_broken = []
    masters_without_transcript = []
    subs_langs = set()
    for m in rows:
        src = _abs_source(m)
        if (src and not os.path.isfile(src)) or (src is None and m.get("location") == "external"):
            channel_broken.append(m["id"])
        if m["id"] in master_ids:
            if any(t.startswith("lang:") for t in (m.get("tags") or "").split(",")):
                pass
            info = job_transcript_info(m["id"])
            if info.get("attached_lang") is None and info.get("source_sub_path") is not None:
                masters_without_transcript.append(m["id"])
    for m in rows:
        if m.get("kind") == "docs" and "type:subs" in (m.get("tags") or ""):
            lg = _sub_lang(m)
            if lg:
                subs_langs.add(lg)
    channel_ready = (not channel_broken) and ok
    return {
        "ok": ok,
        "job": jid,
        "tag": tag,
        "count": len(rows),
        "kinds": kinds,
        "has_silent": any(m.get("kind") == "videos"
                          and "has_audio:0" in (m.get("tags") or "") for m in rows),
        "has_audio": kinds.get("audio", 0) > 0,
        "has_subs": any(m.get("kind") == "docs"
                        and "type:subs" in (m.get("tags") or "") for m in rows),
        "has_notes": kinds.get("docs", 0) > 0,
        "master_ids": master_ids,
        "clip_ids": clip_ids,
        "component_ids": component_ids,
        "clips_missing_parent": clips_missing_parent,
        "asr_ids": asr_ids,
        "missing_thumbs": missing_thumbs,
        "missing_shots": missing_shots,
        "broken_ids": broken_ids,
        "channel_ready": channel_ready,
        "channel_broken": channel_broken,
        "subs_langs": sorted(subs_langs),
        "masters_without_transcript": masters_without_transcript,
        "materials": [
            {"id": m["id"], "kind": m.get("kind"), "name": m.get("name", "")}
            for m in rows[:40]
        ],
    }


def job_lang_readiness(job_id, lang):
    """步骤 7 查询时调用:该 job 是否具备用户点名的 `lang:` 字幕。

    返回 {present, blocking, available_langs}。缺某一种译文是「说明」(blocking=缺这种语言),
    任务仍可按已有语言导出,不整体判死。"""
    lg = normalize_lang_tag(lang) if lang else None
    ck = job_checkup(job_id)
    avail = set(ck.get("subs_langs") or [])
    if not lg:
        return {"present": None, "blocking": None, "available_langs": sorted(avail)}
    present = lg in avail
    return {"present": present, "blocking": (None if present else "missing_lang:" + lg),
            "available_langs": sorted(avail)}


# ───────────── Agentic DAM 补齐能力:治理 / 分发就绪 / 持续学习 ─────────────
# 对应网上 Agentic DAM 最佳实践的 Governance / Distribution / Learning 三类缺口。

_PLACEHOLDER_RE = re.compile(
    r"(?i)(temp|tmp|草稿|占位|placeholder|draft|未命名|untitled|新建|copy|副本|\.bak|test_|_test)"
)


_GOV_SUGGESTIONS = {
    "placeholder": "占位/临时文件：确认无用则删除；否则用 update_tags 补 role:/type: 归类",
    "missing_desc": "缺描述：用 read_text_preview 或 run_visual 看懂内容后补描述，提升可检索性",
    "missing_role": "未分类：用 update_tags 补 role:master / role:clip 与 type: 归类",
    "untagged": "无语义标签：跑 auto_process(autotag=true) 自动打标，或用 update_tags 手工补",
}


def governance_report(limit=50):
    """全库治理/合规只读扫描(Agent「治理合规」技能用)。

    检查:占位/临时文件、缺描述、未分类(无 role:/type:)、无语义标签且无机标。
    返回每类问题与样本 id(各限 limit)。不含任何写操作。
    """
    issues = {"placeholder": [], "missing_desc": [],
              "missing_role": [], "untagged": []}
    scanned = 0
    for m in all_materials():
        scanned += 1
        mid = m["id"]
        name = (m.get("name") or "")
        tags = _material_tag_set(m)
        desc = (m.get("description") or "").strip()
        ai_tags = (m.get("ai_tags") or "").strip()
        if _PLACEHOLDER_RE.search(name):
            issues["placeholder"].append(mid)
        if not desc:
            issues["missing_desc"].append(mid)
        k = m.get("kind") or ""
        if k in VIDEO_LIKE_KINDS and not (
            any(t.startswith("role:") for t in tags)
            or any(t.startswith("type:") for t in tags)
        ):
            issues["missing_role"].append(mid)
        semantic = [t for t in tags
                    if not (t.startswith("job:") or t.startswith("parent:")
                            or t == k or t.startswith("kind:"))]
        if not semantic and not ai_tags:
            issues["untagged"].append(mid)
    # counts 必须在截断**之前**算:治理审计要看**真实总数**,issues 只是供人工核对的样本。
    # (修前的 bug:先 [:limit] 再 counts → 报的是样本数;limit=0 时四类全报 0,
    #   等于「缺描述 305 条」这类真问题被治理报告完全掩盖。)
    counts = {k: len(v) for k, v in issues.items()}
    truncated = {k: (c > limit) for k, c in counts.items()}
    for key in issues:
        issues[key] = issues[key][:limit]
    # P5：每类问题附可执行建议（不只列问题，给下一步动作链）；
    # 只对实际存在问题(counts>0)的类别给建议，零问题类别不产噪声。
    suggestions = {k: v for k, v in _GOV_SUGGESTIONS.items() if counts.get(k)}
    return {
        "scanned": scanned,
        "issues": issues,
        "counts": counts,          # 真实总数(不受 limit 影响)
        "truncated": truncated,    # 标记该类是否被截断,便于调用方判断要不要翻页
        "suggestions": suggestions,
        "sample_limit": limit,
    }


def distribution_readiness(job_id=""):
    """某 job 的分发渠道就绪度评估(只读,复用 job_checkup)。

    判定 channel_ready:体检 ok 且 封面/镜头/clip 父链/标签 齐备。
    返回 blocking 清单(阻碍分发的项)与 checkup 摘要。
    """
    c = job_checkup(job_id)
    if not c.get("ok"):
        return {"job": job_id, "channel_ready": False,
                "reason": c.get("error") or "job_checkup not ok",
                "blocking": ["job_checkup_failed"], "checkup": c}
    blocking = []
    # 步骤 7:源文件打不开、有声母版未挂源语,都写进 blocking(只说明,不把整任务判死)
    if c.get("channel_broken"):
        blocking.append("source_unopenable:" + ",".join(c["channel_broken"][:5]))
    if c.get("masters_without_transcript"):
        blocking.append("master_no_transcript:" + ",".join(c["masters_without_transcript"][:5]))
    if c.get("missing_thumbs"):
        blocking.append("missing_thumbs:" + ",".join(c["missing_thumbs"][:5]))
    if c.get("missing_shots"):
        blocking.append("missing_shots:" + ",".join(c["missing_shots"][:5]))
    if c.get("clips_missing_parent"):
        blocking.append("clips_missing_parent:" + ",".join(c["clips_missing_parent"][:5]))
    if not c.get("master_ids"):
        blocking.append("no_master")
    return {
        "job": job_id,
        "channel_ready": not blocking,
        "reason": "" if not blocking else "blocked_items",
        "blocking": blocking,
        "masters": len(c.get("master_ids", [])),
        "subs_langs": c.get("subs_langs", []),
        "checkup_summary": {
            "kinds": c.get("kinds"),
            "missing_thumbs": len(c.get("missing_thumbs", [])),
            "missing_shots": len(c.get("missing_shots", [])),
            "clips_missing_parent": len(c.get("clips_missing_parent", [])),
            "channel_broken": len(c.get("channel_broken", [])),
            "masters_without_transcript": len(c.get("masters_without_transcript", [])),
        },
    }


_FEEDBACK_PATH = None


def _feedback_path():
    global _FEEDBACK_PATH
    if _FEEDBACK_PATH is None:
        _FEEDBACK_PATH = os.path.join(HUB, ".agent_feedback.jsonl")
    return _FEEDBACK_PATH


def log_feedback(action, accepted, note="", by="agent", lang="",
                orig_query="", translated_query=""):
    """记录一次 Agent 动作被采纳/否决(持续学习闭环,仅追加写)。

    action: 动作名(如 job_checkup/governance_report/update_tags);
    accepted: True=采纳,False=否决(override)。返回累计条数。
    步骤 10:lang/orig_query/translated_query 让「某语言否决」与「该 query 经翻译桥」可追溯——
    否决只对译后的检索词生效,这样英文和简体否决的是同一条(见方案 A 记忆)。
    """
    action = (action or "").strip()
    if not action:
        return {"ok": False, "error": "action required"}
    rec = {"ts": datetime.datetime.now().isoformat(),
           "action": action, "accepted": bool(accepted),
           "note": str(note or ""), "by": str(by or "agent"),
           "lang": str(lang or ""),
           "orig_query": str(orig_query or ""),
           "translated_query": str(translated_query or "")}
    try:
        with open(_feedback_path(), "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except OSError as e:
        return {"ok": False, "error": str(e)}
    n = 0
    try:
        with open(_feedback_path(), "r", encoding="utf-8") as f:
            n = sum(1 for _ in f)
    except OSError:
        n = 0
    return {"ok": True, "action": action, "accepted": bool(accepted), "count": n}


def learning_summary(limit=50):
    """汇总 Agent 反馈学习日志(只读):各动作采纳率 + 近期记录。"""
    path = _feedback_path()
    rows = []
    try:
        with open(path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    continue
    except OSError:
        return {"total": 0, "by_action": {}, "recent": []}
    by_action = {}
    for r in rows:
        a = r.get("action", "?")
        d = by_action.setdefault(a, {"accepted": 0, "overrides": 0, "total": 0})
        d["total"] += 1
        if r.get("accepted"):
            d["accepted"] += 1
        else:
            d["overrides"] += 1
    for a, d in by_action.items():
        d["rate"] = round(d["accepted"] / d["total"], 3) if d["total"] else 0.0
    recent = rows[-limit:] if limit else rows
    return {"total": len(rows), "by_action": by_action, "recent": recent}


# ---------- 步骤 10:反馈否决 → 跨语言 veto(译后词对齐) ----------
_VETO_PATH = None


def _veto_path():
    global _VETO_PATH
    if _VETO_PATH is None:
        _VETO_PATH = os.path.join(HUB, ".agent_vetoes.json")
    return _VETO_PATH


def add_veto(q):
    """把被否决的译后检索词登记为 veto(后续同目标任一语言组装时跳过)。"""
    q = (q or "").strip()
    if not q:
        return
    try:
        data = (json.load(open(_veto_path(), encoding="utf-8"))
                if os.path.isfile(_veto_path()) else [])
    except Exception:
        data = []
    if q not in data:
        data.append(q)
        try:
            with open(_veto_path(), "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
        except OSError:
            pass


def list_vetoes():
    """已登记的 veto 检索词(translated 后的跨语言对齐词)。"""
    try:
        with open(_veto_path(), "r", encoding="utf-8") as f:
            return [x for x in json.load(f) if isinstance(x, str)]
    except Exception:
        return []


def feedback_vetoed_queries():
    """步骤 10:从反馈日志取被否决(accepted=False)的检索词,供 assemble 排除。

    取 translated_query(译后,跨语言对齐)+ orig_query(原文兜底);两者任一命中即排除。"""
    out = set()
    try:
        with open(_feedback_path(), "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if r.get("accepted"):
                    continue
                for k in ("translated_query", "orig_query"):
                    q = (r.get(k) or "").strip()
                    if q:
                        out.add(q)
    except OSError:
        pass
    return out


def split_new_videos(mids, *, force=False):
    """对一批素材 id 里 kind=videos 且有音轨的条目跑 split_video_to_silent_and_audio。
    跳过 role:clip(除非 force)。返回 {ran, ok, results, new_ids}。"""
    results, new_ids = [], []
    for mid in mids or []:
        m = get_material(mid)
        if not m or m.get("kind") != "videos":
            continue
        if is_role_clip(m) and not force:
            results.append({"status": "skipped", "reason": "role:clip", "source_id": mid})
            continue
        r = split_video_to_silent_and_audio(mid, force=force)
        results.append(r)
        if r.get("silent_status") == "added" and r.get("silent_id"):
            new_ids.append(r["silent_id"])
        if r.get("audio_status") == "added" and r.get("audio_id"):
            new_ids.append(r["audio_id"])
    return {
        "ran": len(results),
        "ok": sum(1 for r in results if r.get("status") in ("ok", "reclassified")),
        "results": results,
        "new_ids": new_ids,
    }


if __name__ == "__main__":
    init_hub()
    print("hub initialized at", HUB)
