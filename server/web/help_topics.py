"""手引き「詳しい仕組み」（/help/）を、話題ごとのページに分けて見せる（UI-123）。

/help/ は 30 ほどの節で約 10 万字あり、スマホでは開くのが重く、検索エンジンにも何のページかが
伝わらない。話題の近い節をまとめて、/help/topics/<名前>/ に 1 ページずつ出す。中身は
templates/web/help.html の節を切り出して使う（同じ文を 2 か所に書くと、片方だけ直されてずれる）。
/help/ は、全部を続けて読む人・ページの中を探す人と、前からのリンク（/help/#…）のために残す。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

from django.urls import reverse
from django.utils.translation import gettext_lazy

# help.html の節。節の中に節は入れない（tests/web/test_help_topics.py で確かめる）。節はいつも描く:
# 設定で出し分ける文は、節の中で出し分ける（節ごと消すと、その節のある話題のページが開けない）
SECTION = re.compile(r'<section class="panel" id="([\w-]+)">.*?</section>', re.S)
HEADING = re.compile(r"<h2>(.*?)</h2>", re.S)
IN_PAGE_LINK = re.compile(r'href="#([\w-]+)"')

# どの話題にも入れない節（ほかの手引きへの案内だけなので）
LEFT_OUT = ("first-steps", "ai")

# 節の中の行のうち、ほかの画面からリンクで開く物（行の番号: 行のある節）
ROWS = {
    "standing": "flow",
    "clearance": "island",
    "electronics": "goods",
    "stocks": "money",
    "trade-tenders": "trade",
    "economic-clauses": "diplomacy",
}


@dataclass(frozen=True)
class Topic:
    slug: str
    title: Any  # 見出しと題名
    summary: Any  # 何が書いてあるか。話題の一覧と、検索結果に出る説明にも使う
    sections: tuple[str, ...]  # help.html の節の番号（id）。この順に並べる


TOPICS = (
    Topic(
        "overview",
        gettext_lazy("ゲームの全体と進行の流れ"),
        gettext_lazy(
            "お金と物が国庫・銀行・家計・施設・市場・外国の間を回る全体の図と、1か月（1ターン）に"
            "起きることの順番、暦と更新の間隔を説明します。"
        ),
        ("overview", "flow", "calendar"),
    ),
    Topic(
        "work",
        gettext_lazy("仕事・電力・町の暮らし"),
        gettext_lazy(
            "働く人の集まり方、賃金と失業手当、電力と水力発電、人口と住宅、幸福度、食べ物の不足、"
            "移民など、島の中で毎月起きることの決まりです。"
        ),
        ("island",),
    ),
    Topic(
        "infrastructure",
        gettext_lazy("インフラ・教育と町の段階"),
        gettext_lazy(
            "道路・鉄道・上下水道の整備度が生産や運賃にどう効くか、公共事業と土木業者、教育と技術者、"
            "村が都市へ育つ段階を説明します。"
        ),
        ("infrastructure", "settlements"),
    ),
    Topic(
        "goods",
        gettext_lazy("品目・資源と自然条件"),
        gettext_lazy(
            "品目のつながり、地下資源と探鉱、気候と肥沃度、食べ物・衣料・自動車の買われ方、発電所の"
            "燃料、農場の段階など、物作りと暮らしの決まりです。"
        ),
        ("goods",),
    ),
    Topic(
        "money",
        gettext_lazy("国庫・銀行・企業のお金"),
        gettext_lazy(
            "予算と補助金、国債と中央銀行、銀行の融資と破綻、企業の開業と独立採算、国有化、"
            "株式市場の決まりです。"
        ),
        ("money",),
    ),
    Topic(
        "trade",
        gettext_lazy("貿易・貿易圏と為替"),
        gettext_lazy(
            "港と船、商社、貿易圏と決済通貨、二国間契約と入札、関税と輸出補助、援助、変動相場と"
            "固定相場、外貨の貸し借りの決まりです。"
        ),
        ("trade",),
    ),
    Topic(
        "diplomacy",
        gettext_lazy("外交・条約と公電"),
        gettext_lazy(
            "公電の送り方、宣戦と停戦・講和、条約の提案と破棄、条項の種類、約束を破ったときの"
            "信用の傷、国際会議場を説明します。"
        ),
        ("letters", "diplomacy"),
    ),
    Topic(
        "politics",
        gettext_lazy("政治・選挙と計画経済"),
        gettext_lazy(
            "政情と治安、選挙と議会、憲法改正と経済体制の変更、民主主義・権威主義・全体主義の違い、"
            "計画経済の公定価格と配給の決まりです。"
        ),
        ("politics",),
    ),
    Topic(
        "military",
        gettext_lazy("軍・戦争と内戦"),
        gettext_lazy(
            "兵の集め方と維持、部隊と艦隊、反乱と内戦、陸の戦闘と占領、封鎖、ミサイルと防空、"
            "核兵器、隠した施設、戦争の難民の決まりです。"
        ),
        (
            "military",
            "civil-war",
            "war",
            "land-war",
            "fleet-duties",
            "missiles",
            "nuclear",
            "hidden-facilities",
            "war-refugees",
        ),
    ),
    Topic(
        "orders",
        gettext_lazy("命令・統計と単位の読み方"),
        gettext_lazy(
            "命令の実行と繰り越し、前もって並べる決まり、GDP や失業率などの統計の読み方、量の単位を"
            "説明します。"
        ),
        ("orders", "statistics", "units"),
    ),
    Topic(
        "country",
        gettext_lazy("国のページ・地図・掲示板"),
        gettext_lazy(
            "国の公開ページと賞・記念碑、地図の見え方と変わり方の記録、掲示板の使い方を説明します。"
        ),
        ("country-pages", "map-display", "map-history", "board"),
    ),
    Topic(
        "facilities",
        gettext_lazy("施設と生産方式の一覧"),
        gettext_lazy(
            "全部の施設の、建てられる地形、従業者の数、1ターンに使う物と作る物の一覧です。"
            "鉱山の生産方式と銅の作り方も載せています。"
        ),
        ("facilities",),
    ),
)
_BY_SLUG = {topic.slug: topic for topic in TOPICS}
_BY_SECTION = {section: topic for topic in TOPICS for section in topic.sections}


def find(slug: str) -> Topic | None:
    return _BY_SLUG.get(slug)


def section_url(section: str) -> str:
    """手引きの節（または ROWS の行）の住所。話題のページにあればそのページ、ほかは全部を
    載せた /help/。画面のテンプレートでは {% help_section '節' %} と書く。"""
    topic = _BY_SECTION.get(ROWS.get(section, section))
    page = reverse("help_topic", args=[topic.slug]) if topic else reverse("help")
    return f"{page}#{section}"


def contents(topic: Topic, page: str) -> list[dict[str, str]]:
    """help.html を描いた page から、話題の節を {id, title, html} で取り出す。節の外の節（と
    ROWS の行）へのリンク（href="#…"）は、その節のある話題のページへ向け直す。"""
    found = {m.group(1): m.group(0) for m in SECTION.finditer(page)}

    def link(m: re.Match[str]) -> str:
        target = m.group(1)
        section = ROWS.get(target, target)
        return (
            m.group(0)
            if section not in found or section in topic.sections
            else (f'href="{section_url(target)}"')
        )

    out = []
    for section in topic.sections:
        html = IN_PAGE_LINK.sub(link, found[section])
        heading = HEADING.search(html)
        out.append({"id": section, "title": heading.group(1) if heading else "", "html": html})
    return out
