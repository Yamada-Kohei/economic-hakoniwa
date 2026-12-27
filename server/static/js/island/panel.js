// マスの情報の欄: 選んだマスと、そこにある施設の詳しい情報を出す（インフラの整備度と並んでいる工事、
// 施設の技術者、学校と大学の働きを含む）。
// 島の持ち主には、場所を見て決める命令（建設・建て増し・国の住宅と商店・地名・部隊の移動）と、地図で
// マスを選んで出す命令（インフラの工事（送電線を含む）・開発禁止区域・工業団地とオフィス街）の入口も出す。
// 施設ごとの細かい命令（優先度・生産方式・会計方式・国有化と民営化・補助金・銀行への緊急の貸し出しと
// 破綻処理・施設名・撤去）は施設のページ（server/templates/web/facility.html）で出す（UI-78）。
// 欄は押したマスのそばに出す小さな窓の中にある（狭い画面では下から出す板。窓の開け閉めと位置は
// map/main.js）。地図でマスを選んで出す命令の入口と選んでいる途中の欄は、窓の外の地図の上（tools）に
// 出し、窓を閉じても続けられるようにする。命令を足した結果は地図のそばに出す。

import { turnDate } from "../calendar.js";
import { formatQuantity } from "../quantity.js";
import { escapeHtml, getJson, sendJson } from "./api.js";
import { MilitaryTile } from "./military.js";
import { words } from "../military/common.js";
import { recipeLabel, recipeWords } from "./recipes.js";
import { slowdownHtml } from "./slowdown.js";

const MAX_TILES = 64; // 1つの命令で選べるマスの数（orders.yaml の maxItems と同じ）

// 地図でマスを選んで出す命令（infrastructure は、選んだインフラの種類 kind も送る）
const MARK_MODES = {
  // 送電線もインフラの工事の種類の 1 つ（命令 build_power_line と同じ物。入口が 2 つあって紛らわしかったので、
  // 地図の入口はインフラの工事だけにした。W-345・UI-118）
  infrastructure: { label: "インフラの工事", kind: "build_infrastructure", payload: (tiles, kind) => ({ kind, tiles }) },
  no_dev_on: { label: "開発禁止区域の指定", kind: "set_no_development", payload: (tiles) => ({ tiles, value: true }) },
  no_dev_off: { label: "開発禁止区域の解除", kind: "set_no_development", payload: (tiles) => ({ tiles, value: false }) },
  zone_industrial: { label: "工業団地の指定", kind: "set_zone", payload: (tiles) => ({ zone: "industrial", tiles }) },
  zone_office: { label: "オフィス街の指定", kind: "set_zone", payload: (tiles) => ({ zone: "office", tiles }) },
  zone_commercial: { label: "商業地の指定", kind: "set_zone", payload: (tiles) => ({ zone: "commercial", tiles }) },
  zone_none: { label: "区域の指定の解除", kind: "set_zone", payload: (tiles) => ({ zone: "none", tiles }) },
};

// 気候で使えない作り方に付ける注記（寒冷の島の綿・嗜好品など）
const CLIMATE_NOTE = "この気候では使えない";

export class TilePanel {
  /**
   * el: 欄の要素（data-tile-url に「…/tiles/0,0」、data-check-url に命令の確認の URL、
   *     data-resources に島の地下資源、data-producible に島で生産できる資源。どちらもカンマ区切り）
   * options: orders（命令の列。持ち主でなければ null）、marked（印を付けたマスの Set）、onMarkedChange、
   *          tools（地図でマスを選んで出す命令の入口を出す、窓の外の要素）、
   *          notice（命令を足した結果を出す、地図のそばの要素）、
   *          onInfraKind（インフラの工事のマスを選び始めたときと、種類を変えたときに種類を渡す）
   */
  constructor(el, defs, map, options = {}) {
    this.el = el;
    this.defs = defs;
    this.map = map;
    this.resources = idSet(el.dataset.resources);
    this.producible = el.dataset.producible == null ? null : idSet(el.dataset.producible);
    // 気候で使えない作り方（「施設:作り方」。寒冷の島の綿・嗜好品など）
    this.climateUnusable = idSet(el.dataset.climateUnusable || "");
    // 探鉱（MI-68）: 持ち主の島で探鉱を始められる資源と、探鉱隊を置ける地形（島の画面が json_script で渡す）
    const explore = document.getElementById("explore-choices");
    this.exploration = explore ? JSON.parse(explore.textContent || "{}") : {};
    this.orders = options.orders || null;
    this.marked = options.marked || new Set();
    this.onMarkedChange = options.onMarkedChange || (() => {});
    this.tools = options.tools || null;
    this.notice = options.notice || null;
    this.onInfraKind = options.onInfraKind || (() => {});
    this.infraKind = Object.keys(defs.infrastructure || {})[0] || null;
    this.mode = null;
    this.tile = null;
    this.info = null;
    this.request = 0;
    this.military = this.orders && el.dataset.militaryUrl ? new MilitaryTile(this) : null;
    for (const target of [el, this.tools]) {
      target?.addEventListener("click", (e) => this.handleClick(e));
      target?.addEventListener("change", (e) => this.handleChange(e));
    }
    this.render();
  }

  /** 地図でマスを選んでいる途中か。 */
  get marking() {
    return this.mode !== null || this.military?.picking != null;
  }

  async show(tile) {
    this.tile = tile;
    this.info = null;
    if (this.notice) this.notice.textContent = "";
    this.el.scrollTop = 0; // 新しいマスは窓の上の端から見せる
    this.render(); // 読み込む間は「読み込み中…」（前のマスの中身や命令の欄を残さない）
    if (!tile) return;
    const request = ++this.request;
    this.el.setAttribute("aria-busy", "true");
    try {
      const [info] = await Promise.all([
        getJson(this.el.dataset.tileUrl.replace(/0,0$/, `${tile.x},${tile.y}`)),
        this.military?.load(),
      ]);
      if (request !== this.request) return; // 待つ間に別のマスが選ばれた
      this.info = info;
    } catch {
      if (request !== this.request) return;
      this.info = { error: true };
    } finally {
      this.el.removeAttribute("aria-busy");
    }
    this.render();
  }

  toggleMark(tile) {
    if (this.military?.picking != null) {
      this.military.choose(tile);
      return;
    }
    const key = `${tile.x},${tile.y}`;
    if (this.marked.has(key)) this.marked.delete(key);
    else if (this.marked.size < MAX_TILES) this.marked.add(key);
    this.onMarkedChange();
    this.render();
  }

  // --- 表示 -----------------------------------------------------------------

  render() {
    if (this.tools) {
      // 中身が変わったときだけ書き換える（押したボタンのフォーカスと読み上げを保つ）
      const tools = this.military?.picking != null ? this.military.pickingHtml()
        : this.orders ? (this.mode ? this.markingHtml() : this.markButtonsHtml()) : "";
      if (tools !== this.toolsHtml) this.tools.innerHTML = this.toolsHtml = tools;
    }
    const parts = [];
    if (!this.tile) {
      parts.push(`<p class="muted">マスを選択すると、ここに詳細が表示されます。</p>`);
    } else if (!this.info) {
      parts.push(`<p class="muted">読み込み中…</p>`);
    } else if (this.info.error) {
      parts.push(`<p class="error">マスの情報を取得できませんでした。</p>`);
    } else {
      // 建物があれば建物（名前・種類・所有・収支…）を先に、地名・地形などマスの中身はその後に
      // （2026-12-06 本人「最初に地形の名前、後地名。そうじゃなくて最初に建物の名前が出るように」）
      if (this.info.facility) parts.push(this.facilityHtml(this.info.facility, this.info.facility_water));
      parts.push(this.tileHtml(this.info));
      const index = this.tile.y * this.map.size + this.tile.x;
      const w = words();
      if (this.map.fallout?.[index] > 0) parts.push(`<p class="military-warning">${escapeHtml(w.fallout)}: ${this.map.fallout[index]}</p>`);
      const occupier = this.map.occupied?.[index];
      if (occupier) parts.push(`<p class="military-warning">${escapeHtml(occupier === -1 ? w.rebelHeld : `${w.occupied}: ${occupier}`)}</p>`);
      if (this.military) parts.push(this.military.html(this.tile));
      if (this.orders) parts.push(this.actionsHtml(this.info));
    }
    this.el.innerHTML = parts.join("");
    if (this.orders && this.info && !this.info.facility) this.checkBuild();
  }

  tileHtml(t) {
    const rows = [["地形", t.terrain_name]];
    if (t.place) rows.unshift(["地名", t.place]);
    if (t.capital) rows.unshift(["首都", t.capital_name || "（名称なし）"]);
    if (t.population) rows.push(["人口", `${t.population.toLocaleString()} 人`]);
    if (t.employed) rows.push(["就業者", `${t.employed.toLocaleString()} 人`]);
    if (t.happiness != null && t.population) rows.push(["幸福度", Math.round(t.happiness)]);
    if (t.power != null && t.population) rows.push(["電力充足率", `${Math.round(t.power / 10)}%`]);
    if (t.pollution) rows.push(["汚染度", t.pollution]);
    if (t.fertility != null) rows.push(["肥沃度", t.fertility.toFixed(2)]);
    if (t.water) {
      // 山のマスに水力発電所を建てたときの出力の見込み（周りの山と森の水を、近くの水力発電所と分け合った量）
      const w = t.water;
      const note = w.buildable ? "" : `（${w.min}% に届かないので建てられません）`;
      rows.push([`${w.kind_name}の見込み`, `全力の ${w.percent}%${note}`]);
    }
    for (const i of t.infra || []) {
      const keep = i.keep > i.level ? `（維持の目標 ${i.keep}%）` : "";
      const grid = this.defs.infrastructure?.[i.kind]?.role === "power" ? (t.power_line ? "・電力を通します" : "・電力を通すには整備度が足りません") : "";
      rows.push([`${i.name}の整備度`, `${i.level}%${keep}${grid}`]);
    }
    if (t.power_line && !t.infra?.length) rows.push(["送電線", "あり"]);
    if (t.works?.length) {
      const list = t.works.map((w) => `${w.name}（${w.position} 番目）`).join("、");
      rows.push(["インフラの工事", `${list} ／ 列は全 ${t.works_total} マス`]);
      if (t.works_why) rows.push(["工事の状況", t.works_why]);
    }
    if (t.zone === "no_development") rows.push(["開発", "禁止区域（町が形成されません）"]);
    if (t.zone === "industrial") rows.push(["区域", "工業団地（民営の工場が採算を見て建ちます）"]);
    if (t.zone === "office") {
      // 企業向けサービスの事業所（設計書 17）は、切り替えが入の世界の定義にだけある
      const office = this.defs.facilities?.service_office;
      rows.push(["区域", office
        ? interpolate(gettext("オフィス街（銀行・商社・証券取引所・%(office)sが建ちます）"), { office: office.name }, true)
        : "オフィス街（銀行・商社・証券取引所が建ちます）"]);
    }
    if (t.zone === "commercial") rows.push(["区域", "商業地（企業が採算を見て百貨店を建てます）"]);
    if (t.capital_buildings?.length) rows.push(["首都の建物", t.capital_buildings.join("・")]);
    const title = t.capital ? `首都 ${t.capital_name || ""}（${t.x}, ${t.y}）` : `(${t.x}, ${t.y})`;
    return `<h3>${escapeHtml(title)}</h3>${table(rows)}`;
  }

  facilityHtml(f, water) {
    if (f.level_name) {
      // 町（住宅地）には名前を付けない。段階と、次の段階に育つのに要る資源を出す
      const rows = [["段階", f.level_name], ["居住上限", `${f.capacity.toLocaleString()} 人`]];
      // 住まいの広さ（W-201）: 延べ床と、住む人の1人あたりの広さ・望む広さ
      if (f.floor_m2 != null) rows.push(["延べ床", `${f.floor_m2.toLocaleString()} ㎡`]);
      if (f.space != null) rows.push(["1人あたりの広さ", `${f.space} ㎡（住む人の望みは ${f.space_wanted} ㎡）`]);
      // 国の床（公営住宅。W-190・W-202）と、命令の工事の目標
      if (f.public_floor) rows.push(["国の床", `${(f.public_floor * f.floor_m2 / f.capacity).toLocaleString()} ㎡（家賃を国庫に払います）`]);
      if (f.housing_work) rows.push(["国の住宅の工事", `目標の床 ${f.housing_work.toLocaleString()} 人分まで、資材が買えた分だけ少しずつ足します`]);
      if (f.housing_work_why) rows.push(["工事が待つ理由", f.housing_work_why]);
      // 町の商店（回7）: 町の段階ごとに建てられる数が決まる
      if (f.shop_slots != null) rows.push(["商店", `${(f.shops || 0).toLocaleString()} / ${f.shop_slots.toLocaleString()} 軒`]);
      if (f.next_level_name) {
        const need = f.next_materials?.length ? goodsText(f.next_materials) : "なし";
        rows.push([`${f.next_level_name}への発展に必要な資源`, need]);
      }
      return `<h3>${escapeHtml(f.level_name)}</h3>${table(rows)}`;
    }
    const rows = [["種類", f.kind_name], ["所有", `${f.owner_name}・${f.accounting_name}`]];
    if (f.firm_name) rows.push(["企業", f.firm_name]);
    // 規模（段6 A3）: 同じマスに同じ施設を建てると建て増しの工事になり、済むと規模が 1 つ上がる
    if (f.size > 1 || f.expanding) rows.push(["規模", `${f.size}${f.expanding ? `（建て増しの工事 ${f.expanding} 件）` : ""}`]);
    // 建て増し・クレーンの工事の進み（公開世界 #31/21）
    if (f.works && f.works.length) rows.push([f.works_label, f.works.join("／")]);
    // 農場などの段階（W-190・W-208）: 手作業・機械化・近代化。同じマスに同じ施設を建てると次の段階への工事になる
    if (f.grade_name) {
      rows.push(["段階", f.grade_name]);
      if (f.machines != null) rows.push(["機械", `${Math.round(f.machines * 100)}%${f.machines < 1 ? "（傷んだ分は手作業に戻ります）" : ""}`]);
      if (f.grade_next && f.built) rows.push([`${f.grade_next.name}への工事`, `${goodsText(f.grade_next.materials)}・${buildTime(f.grade_next.turns)}・同じマスに同じ施設を建てる命令`]);
    }
    if (f.recipe_name) rows.push([recipeWords().method, recipeLabel(f.recipe,
      this.defs.facilities[f.kind]?.recipes?.[f.recipe], f.recipe_name)]);
    if (!f.built) {
      if (f.private_site) rows.push(["建設", "民間の資本が自分の資金で建設中"]);
      if (f.site_work) rows.push(["造成", "工業団地の外の空き地を造成して建てています（工期・人手・資材が多くかかります）"]);
      rows.push(["建設進捗", interpolate(gettext("%(pct)s（資材と人手がそろえば工期 %(turns)s ターン）"),
        { pct: `${Math.round(f.progress * 100)}%`, turns: f.turns }, true)]);
      rows.push(["建設労働者", `${f.workers.toLocaleString()} / ${f.workers_needed.toLocaleString()} 人`]);
      if (f.materials.length) rows.push(["建設資材", goodsText(f.materials)]);
      if (f.material_estimate != null) {
        rows.push(["見積り（着工時の資材費）", f.material_estimate.toLocaleString()]);
        rows.push(["今の値段での残りの費用（資材費）", f.remaining_material_cost.toLocaleString()]);
      }
    } else if (f.workers_needed != null && !f.monument) {
      rows.push(["従業者", `${f.workers.toLocaleString()} / ${f.workers_needed.toLocaleString()} 人`]);
      rows.push(["稼働率", `${Math.round(f.operating_rate * 100)}%`]);
      // 水力発電所（W-148）: 川の水で出る分。近くの水力発電所と水を分け合い、雨の少ない年は下がる
      if (water && water.lake == null) rows.push(["水の量（全力に対して）", `${water.percent}%（場所は ${water.site}%、今年の雨は平年の ${water.year}%）`]);
      // ダムの湖（W-154）: 月ごとの川の流れをためて使う。乾季や冬に湖が空になると、流れ込む分だけで動く。
      // 出る分は今月の水、場所は年の平均なので、2 つを掛けた数にはならない
      if (water && water.lake != null) {
        rows.push([gettext("今月の水の量（全力に対して）"),
          interpolate(gettext("%(percent)s%（場所は年の平均で %(site)s%、今年の雨は平年の %(year)s%）"), water, true)]);
        rows.push([gettext("ダムの湖の水"),
          interpolate(gettext("全力の水の %(lake)s か月分（ためられるのは %(storage)s か月分）"), water, true)]);
      }
      // 設備の傷み（回6）: 傷んだ分は作れない。割合は 100 未満を切り捨て（99.7% が四捨五入で
      // 「100%（傷んだ分は作れません）」と出るのを防ぐ。施設のページの _pct と同じ決まり）
      if (f.equipment != null) {
        const pct = f.equipment * 100;
        rows.push(["設備", `${pct < 100 ? Math.floor(pct + 1e-9) : Math.round(pct)}%${f.equipment < 1 ? "（傷んだ分は作れません）" : ""}`]);
      }
      // 傷んだ設備を直すのに要る資材（UI-124。持ち主だけ。文は施設のページと同じ）
      if (f.equipment_repair) rows.push([gettext("設備を直す資材"), f.equipment_repair.text]);
      // 企業向けサービス（設計書 17）: 買った設備の保守と、事業所の売れ行き（持ち主だけ。文は施設のページと同じ）
      if (f.upkeep) rows.push([gettext("設備の保守"), f.upkeep.text]);
      if (f.office) rows.push([gettext("サービスの売れ行き"), f.office.text]);
      if (f.wage != null) rows.push(["賃金（1人1ターン）", f.wage.toLocaleString()]);
      // 土木業者（W-270）: 受けた工事・届けた工事・全力（直営の作業員の人数に直した単位）と単価
      if (f.contract) {
        const c = f.contract;
        rows.push(["受けた工事", `維持 ${c.upkeep.toLocaleString()}・新しい工事 ${c.build.toLocaleString()}（届けた ${c.delivered.toLocaleString()} / 全力 ${c.full.toLocaleString()}。直営の作業員の人数に直して）`]);
        rows.push(["工事の単価", c.treasury ? "国庫直轄（代金のやり取りはなく、賃金を公共事業費から払います）"
          : `${c.price.toLocaleString()}（予定価格 ${c.ceiling.toLocaleString()}。直営の作業員1人・1ターン分あたり）`]);
        if (c.machines) rows.push(["重機", `${c.machines.toLocaleString()} 台（このターン動いた ${c.machines_working.toLocaleString()} 台）`]);
      }
      if (f.engineers_needed) {
        const seats = f.engineers_wanted !== f.engineers_needed ? `（技術者の席 ${f.engineers_wanted.toLocaleString()}）` : "";
        rows.push(["うち技術者", `${f.engineers.toLocaleString()} / ${f.engineers_needed.toLocaleString()} 人${seats}`]);
      }
      if (f.engineer_wage != null) rows.push(["技術者の賃金（1人1ターン）", f.engineer_wage.toLocaleString()]);
      if (f.engineers_general) rows.push(["一般の仕事に就いた技術者", `${f.engineers_general.toLocaleString()} 人`]);
      if (f.education) rows.push(["教育", f.education]);
      if (f.inputs?.length) rows.push(["投入（1ターン）", goodsText(f.inputs)]);
      // 製鉄所が鉄くずを混ぜているとき（FM-88）: 投入に鉄くずが加わり、ほかの原料と人手が減るわけ
      if (f.mixing) rows.push([f.mixing.label, f.mixing.text]);
      if (f.outputs?.length) rows.push(["産出（1ターン）", goodsText(f.outputs)]);
      // 畑を作り替えている途中: 前の作物の畑（要る原料）と、蒔いて育てている畑（収穫の始まる月）
      if (f.transition) rows.push(["作付けの切り替え", f.transition.text.replace(/^作り替えの途中: /, "")]);
    }
    if (f.priority != null) rows.push(["優先度", `${f.priority}${f.priority_changed ? "（変更済み）" : ""}`]);
    // 命令で出した切り替えと補助金（命令の欄は施設のページ。UI-78）
    if (f.recipe_next_name) rows.push([recipeWords().change, recipeWords().next.replace("{name}", f.recipe_next_name)]);
    if (f.subsidies?.length) rows.push(["補助金", f.subsidies.join("、")]);
    if (f.status_text) rows.push(["状態", f.status_text]);
    // 生産調整中・生産停止中は、わけと一緒に打てる手を下の欄に出す（W-250）
    if (f.hint && !f.slowdown) rows.push(["できること", f.hint]);
    if (f.halted_until != null) rows.push(["停止期間", `${turnDate(f.halted_until)}まで`]);
    if (f.closing != null) {
      const c = f.closing_sale;
      const sale = c ? `居抜きで売りに出しています（売り値 ${c.price}）。${turnDate(c.until)}までに売れなければ借入を返してマスを空けます` : "在庫を売っています";
      rows.push(["閉鎖", `${turnDate(f.closing)}から閉鎖中。${sale}`]);
    }
    if (f.foreclosed) {
      const s = f.foreclosed;
      const run = s.running ? "管財人として動かしながら売りに出しています" : "止めたまま売りに出しています";
      const cut = s.next_cut != null ? `売れなければ${turnDate(s.next_cut)}に下げます` : "売り値は下限です";
      rows.push(["管財人", `${s.bank}が${run}。売り値 ${s.price}（${cut}）。売れないまま動かない・赤字・設備の傷みが続けば取り壊します`]);
      // 期限と取り壊す時（歯止めが入の世界だけ。文はサーバーが作る）
      for (const note of s.notes || []) rows.push([note.label, note.text]);
    }
    if (f.stock.length) rows.push(["施設在庫", goodsText(f.stock)]);
    for (const fuel of f.fuel_reserves || []) {
      const months = fuel.months == null ? "使用量未観測" : `約 ${fuel.months.toFixed(1)} か月分`;
      rows.push([`${fuel.name}の備え`, `${formatQuantity(fuel.amount)} ${fuel.unit}（${months}）。目標 ${formatQuantity(fuel.target_amount)} ${fuel.unit}（使う見込みの ${fuel.target_months} か月分）`]);
    }
    // 回収業者: 都市鉱山の量と集まる見込み（UI-122。文は server/web/urban_mine.py）
    for (const mined of f.urban_mine || []) rows.push(...mined.rows.map((r) => [r.label, r.text]));
    const parts = [`<h3>${escapeHtml(f.name)}</h3>${this.facilityLink(f)}${table(rows)}`];
    if (f.slowdown) parts.push(slowdownHtml(f.slowdown));
    if (f.owner === "private" && Object.keys(this.defs.facilities[f.kind]?.recipes || {}).length > 1) {
      parts.push(`<p class="hint">${escapeHtml(recipeWords().ownershipHint)}</p>`);
    }
    if (f.monument) parts.push(this.monumentHtml(f.monument, f.number));
    if (f.bank) parts.push(bankHtml(f.bank));
    parts.push(this.booksHtml(f.books));
    if (f.loans?.length) parts.push(loansHtml(f.loans));
    return parts.join("");
  }

  /** 施設のページ（UI-72・UI-78）の URL（渡されていない画面と、番号のない施設は ""）。 */
  facilityUrl(f) {
    const base = this.el?.dataset.facilityUrl;
    if (!base || f.number == null) return "";
    return base.replace(/\/0\/$/, `/${encodeURIComponent(f.number)}/`);
  }

  /** 施設のページへのリンク。施設ごとの細かい命令と帳簿の推移はそこにある（UI-78）。 */
  facilityLink(f) {
    const url = this.facilityUrl(f);
    if (!url) return "";
    const text = this.orders ? "施設のページで命令を出す" : "施設のページを開く";
    return `<p class="facility-page-link"><a href="${escapeHtml(url)}">${text}</a></p>`;
  }

  /** 命令の欄の、施設のページで出す命令の案内（地図に残るのは建設・建て増し・地名など場所の命令）。 */
  facilityPageNote(f) {
    const url = this.facilityUrl(f);
    if (!url) return "";
    return `<p class="hint facility-page-note">優先度・生産方式・会計方式・国有化と民営化・補助金・施設名・撤去など、この施設への命令は施設のページで出します。
      <a href="${escapeHtml(url)}#actions">施設のページで命令を出す</a></p>`;
  }

  /** 記念碑の碑文（自動の文と、足した文）と、自作の記念碑の絵。 */
  monumentHtml(m, number) {
    const lines = [m.text, ...(m.note || [])].map((line) => escapeHtml(line)).join("<br>");
    const image = m.image ? `<img src="${escapeHtml(m.image)}" alt="" width="96" height="96" class="monument-image">`
      : `<span class="monument-image monument-placeholder" aria-hidden="true">▥</span>`;
    const built = m.built_turn != null && this.info.facility.built
      ? `<p class="hint">${escapeHtml(this.el.dataset.monumentBuilt)}: ${escapeHtml(turnDate(m.built_turn))}</p>` : "";
    const edit = this.orders && m.image && this.el.dataset.countryUrl
      ? `<a class="monument-edit-link" href="${escapeHtml(this.el.dataset.countryUrl)}#edit-monument-${encodeURIComponent(number)}">${escapeHtml(this.el.dataset.monumentEdit)}</a>` : "";
    return `<section class="monument"><h4>${escapeHtml(this.el.dataset.monumentInscription)}</h4>
      <div class="monument-body">${image}<div class="monument-copy">${built}<blockquote class="inscription">${lines}</blockquote></div></div>${edit}</section>`;
  }

  /** 記念碑を建てるときの、碑文に足す文の入力欄（記念碑でなければ空）。 */
  noteField(facility) {
    if (!this.defs.facilities[facility]?.monument) return "";
    return `<label>碑文に足す文（2 行まで・1 行 40 字まで。空欄なら自動の碑文だけ）<br>
      <textarea name="note" rows="2" maxlength="81" class="wide"></textarea></label>`;
  }

  /** 施設の収支（直近のターンの内訳と、直近の数ターンの損益の合計）と預金。 */
  booksHtml(b) {
    if (!b) return "";
    const rows = b.rows.map((r) => [r.label, r.text]);
    // 売上の無い国の施設（役所・学校など）は損益の代わりにかかった費用（国の予算でまかなう）
    const totalLabel = b.budget
      ? interpolate(gettext("かかった費用（直近 %(turns)s ターンの合計）"), { turns: b.turns }, true)
      : `損益（直近 ${b.turns} ターンの合計）`;
    rows.push([totalLabel, b.profit_total]);
    if (b.deposit != null) rows.push([b.deposit_label || "預金", b.deposit]);
    if (b.debt) rows.push(["借入", b.debt]);
    const result = b.profit < 0 && !b.budget ? "（赤字）" : "";
    return `<h4>収支${result} <small class="heading-date">${escapeHtml(turnDate(b.turn))}</small></h4>${table(rows)}`;
  }

  actionsHtml(t) {
    const placeForm = t.place
      ? `
        <form class="actions" data-form="place">
          <h4>地名の変更（この区画: ${escapeHtml(t.place)}）</h4>
          <input name="name" maxlength="16" required placeholder="新しい地名">
          <button type="submit">命令に追加</button>
        </form>`
      : "";
    const f = t.facility;
    if (!f) {
      if (!this.defs.terrain[t.terrain]?.land) return this.reclaimForm(t);
      const choices = this.buildChoices(t.terrain);
      if (!choices.length) return `<p class="muted">この地形に建設できる施設はありません。</p>${this.exploreForm(t.terrain)}${this.clearForm(t.terrain)}${placeForm}`;
      const options = choices
        .map(([id, d]) => {
          const note = this.facilityNote(id, d);
          return `<option value="${id}">${escapeHtml(d.name)}${note ? `（${note}）` : ""}</option>`;
        })
        .join("");
      return `
        <form class="actions" data-form="build">
          <h4>建設</h4>
          <label>施設 <select name="facility">${options}</select></label>
          <div data-slot="recipe">${this.recipeSelect(choices[0][0])}</div>
          <label>名称（空欄なら自動） <input name="name" maxlength="32"></label>
          <span data-slot="note">${this.noteField(choices[0][0])}</span>
          <div data-slot="hide">${this.hideField(choices[0][0])}</div>
          <p class="hint" data-slot="build-info">${this.buildInfo(choices[0][0])}</p>
          <p class="hint" data-slot="commute"></p>
          <p class="warning" data-slot="check" aria-live="polite"></p>
          <button type="submit">命令に追加</button>
        </form>${this.exploreForm(t.terrain)}${this.clearForm(t.terrain)}${this.housingForm(null)}${placeForm}`;
    }
    const isHousing = f.kind === this.defs.housing;
    const parts = [];
    if (isHousing) parts.push(this.housingForm(f));
    if (isHousing && f.relocate && f.crowded > 0) parts.push(this.relocateForm(f));
    if (isHousing && f.shop_slots) {
      // 町の商店（回7）: 町のマスを選んで建てる。入る数は町の段階で決まる
      const full = (f.shops || 0) >= f.shop_slots;
      parts.push(`
        <form class="actions" data-form="shop">
          <h4>商店の建設（この町に ${(f.shops || 0).toLocaleString()} / ${f.shop_slots.toLocaleString()} 軒）</h4>
          <label>名称（空欄なら自動） <input name="name" maxlength="32"></label>
          ${full ? `<p class="warning">この町には、もう商店が入りません（町が育つと増えます）。</p>` : ""}
          <button type="submit">命令に追加</button>
        </form>`);
    }
    if (f.expand) {
      // 同じマスに同じ施設を建てる命令（build）: 農場は次の段階への工事、ほかは規模を上げる建て増し
      const e = f.expand;
      const cost = `資材 ${goodsText(e.materials)}・${buildTime(e.turns)}`;
      parts.push(`
        <form class="actions" data-form="expand">
          <h4>${escapeHtml(e.label)}</h4>
          <input type="hidden" name="facility" value="${escapeHtml(e.facility)}">
          <p class="hint">${escapeHtml(cost)}</p>
          ${e.problem ? `<p class="warning">現状では建設できません: ${escapeHtml(e.problem)}</p>` : ""}
          <button type="submit">命令に追加</button>
        </form>`);
    }
    if (f.crane && !f.crane.installed) {
      const c = f.crane;
      parts.push(`
        <form class="actions" data-form="crane">
          <h4>${escapeHtml(c.label)}</h4>
          <input type="hidden" name="facility" value="${escapeHtml(c.facility)}">
          <p class="hint">${escapeHtml(`${goodsText(c.materials)} / ${c.turns}`)}</p>
          ${c.problem ? `<p class="warning">${escapeHtml(c.problem)}</p>` : ""}
          <button type="submit">${escapeHtml(c.button)}</button>
        </form>`);
    } else if (f.crane?.installed) {
      parts.push(`<p class="hint">${escapeHtml(f.crane.note)}</p>`);
    }
    if (isHousing && !t.capital && f.evict) {
      // 補償つきの立ち退き（W-287）: 民主主義の国は、人の住む町を撤去でなく立ち退きで取り壊す。ボタンは
      // 補償の要る体制（f.evict が真）にだけ出す。権威主義・全体主義の国は撤去のボタンのままで、立ち退きの
      // 命令は JSON API と MCP から出せる（ネオンの見直し #9627）
      parts.push(`
        <p class="actions"><button type="button" data-action="evict">${escapeHtml(gettext("立ち退き（補償つき・命令に追加）"))}</button></p>
        <p class="hint">${escapeHtml(gettext("人の住む町は、家・店・引っ越しの補償を国庫から払う立ち退きでしか取り壊せません（議会のある国は過半数の賛成が要ります）。"))}</p>`);
    } else if (isHousing && !t.capital) {
      // 町（住宅地）は施設のページを持たないので、撤去は地図に残す（UI-77）
      parts.push(`<p class="actions"><button type="button" data-action="demolish">撤去（命令に追加）</button></p>`);
    }
    if (!isHousing) parts.push(this.facilityPageNote(f));
    parts.push(placeForm);
    return parts.join("");
  }

  /** 国の住宅を建てる（命令 build_housing。W-190・W-202）。町のマスか、町を置ける空いた平地に。 */
  housingForm(f) {
    const heading = f ? "国の住宅を建てる（床を足す）" : "町を置く（国の住宅）";
    return `
      <form class="actions" data-form="housing">
        <h4>${heading}</h4>
        <p class="hint">国が住宅費の予算で資材を市場で買い、毎月少しずつ床を足します。住む人は国の床の家賃を国庫に払います。通勤圏に空いた平地があっても、高層の段階まで育てられます。</p>
        <label>足す床（最低の広さで住める人数） <input name="floors" type="number" min="1" step="1" required></label>
        <button type="submit">命令に追加</button>
      </form>`;
  }

  /** 強制移住（命令 force_relocate。W-286）。権威主義・全体主義の国で、過密の町の人を指した町へ移す。 */
  relocateForm(f) {
    const towns = (this.map.facilities || [])
      .filter((g) => g.kind === this.defs.housing && !(g.x === this.tile.x && g.y === this.tile.y))
      .map((g) => `<option value="${g.x},${g.y}">${escapeHtml(this.defs.settlements?.[g.level]?.name || "町")} (${g.x}, ${g.y})</option>`)
      .join("");
    if (!towns) return "";
    return `
      <form class="actions" data-form="relocate">
        <h4>強制移住（住める数を超えた ${f.crowded.toLocaleString()} 人まで）</h4>
        <p class="hint">国が運ぶ費用を国庫から運送業に払い、指した町へ移します。移る月は働かず、1 年のあいだ政情の目標が下がります。着いた町が住める数を超えれば、そこが過密になります。空きのある町へは、命じなくても人が自分で移ります。</p>
        <label>移す先 <select name="target">${towns}</select></label>
        <label>人数 <input name="count" type="number" min="1" max="${f.crowded}" step="1" value="${f.crowded}" required></label>
        <button type="submit">命令に追加</button>
      </form>`;
  }

  /** この地形に建てられる施設。この島で使える生産方式があり、数の上限に達していない施設を先に並べる。 */
  buildChoices(terrain) {
    // 町の中に入る店（site: town）は空きマスには建たない（町のマスの欄から建てる）
    const choices = Object.entries(this.defs.facilities).filter(([, d]) => d.buildable && !d.site && d.terrain.includes(terrain));
    const usable = ([id, d]) => !this.facilityNote(id, d);
    return [...choices.filter(usable), ...choices.filter((c) => !usable(c))];
  }

  /** 島にある（工事中を含む）施設 kind の数。 */
  facilityCount(kind) {
    return (this.map.facilities || []).filter((f) => f.kind === kind).length;
  }

  /** この島で生産方式が使えないわけ（使えれば ""）。key は「施設:作り方」。 */
  recipeProblem(recipe, key = "") {
    const resource = recipe.requires_resource;
    if (resource && !this.resources.has(resource)) return "地下資源なし";
    if (key && this.climateUnusable?.has(key)) return CLIMATE_NOTE;
    if (this.producible && Object.keys(recipe.inputs).some((g) => !this.producible.has(g))) return "原料は輸入が必要";
    return "";
  }

  /** 1国が持てる数。鉱山は 2 と、島が持つ掘れる鉱業資源の数の大きい方（FM-66）。 */
  islandLimit(d) {
    if (!d.limit_by_resources) return d.max_per_island;
    const usable = new Set(Object.values(d.recipes).map((r) => r.requires_resource).filter(Boolean));
    return Math.max(d.max_per_island, [...usable].filter((g) => this.resources.has(g)).length);
  }

  /** 建てられない施設に付ける注記（数の上限に達した、どの生産方式もこの島で使えない。建てられれば ""）。 */
  facilityNote(id, d) {
    if (d.max_per_island != null && this.facilityCount(id) >= this.islandLimit(d)) return "上限に達しています";
    const problems = Object.entries(d.recipes).map(([rid, r]) => this.recipeProblem(r, `${id}:${rid}`));
    if (problems.some((p) => !p)) return "";
    for (const why of ["原料は輸入が必要", CLIMATE_NOTE]) if (problems.includes(why)) return why;
    return "地下資源なし";
  }

  recipeSelect(facility) {
    const recipes = Object.entries(this.defs.facilities[facility]?.recipes || {});
    if (recipes.length <= 1) return "";
    // この島で使える生産方式を初めから選んでおく
    const chosen = recipes.find(([id, r]) => !this.recipeProblem(r, `${facility}:${id}`))?.[0];
    const options = recipes
      .map(([id, r]) => {
        const problem = this.recipeProblem(r, `${facility}:${id}`);
        const selected = id === chosen ? " selected" : "";
        return `<option value="${escapeHtml(id)}"${selected}>${escapeHtml(recipeLabel(id, r))}${problem ? `（${problem}）` : ""}</option>`;
      })
      .join("");
    return `${this.recipeHint(facility)}<label>${escapeHtml(recipeWords().method)} <select class="recipe-select" name="recipe">${options}</select></label>`;
  }

  recipeHint(facility) {
    const w = recipeWords();
    const recipes = Object.values(this.defs.facilities[facility]?.recipes || {});
    const electronics = recipes.some((r) => Object.hasOwn(r.inputs || {}, "electronics"));
    return (electronics ? `<p class="hint">${escapeHtml(w.electronicsHint)}</p>` : "") +
      `<p class="hint">${escapeHtml(w.ownershipHint)}</p>`;
  }

  /** 選んでいる生産方式の原料をこの島で生産できないときの注意（なければ ""）。 */
  inputWarning(payload) {
    const recipes = this.defs.facilities[payload.facility]?.recipes || {};
    const recipe = recipes[payload.recipe ?? Object.keys(recipes)[0]];
    if (!recipe || !this.producible) return "";
    const missing = Object.keys(recipe.inputs).filter((g) => !this.producible.has(g));
    if (!missing.length) return "";
    const names = missing.map((g) => this.goodName(g)).join("・");
    return `原料の${names}は国内では作れず、輸入が必要です。貿易での入手先・外貨・船と港を確かめてください。国内で作れないことだけでは、操業できないとは限りません。`;
  }

  buildInfo(facility, recipe) {
    const d = this.defs.facilities[facility];
    if (!d) return "";
    const r = d.recipes?.[recipe] || Object.values(d.recipes || {})[0] || {};
    // 段階の作り方の農場は、その段階までの工事を足した工期と資材（W-257）
    const c = { ...d.construction, ...(r.construction || {}) };
    const bits = [buildTime(c.turns)];
    if (c.labor) bits.push(`建設労働者 ${c.labor.toLocaleString()} 人`);
    if (!d.monument) bits.push(`完成後の従業者 ${(r.workers ?? d.workers).toLocaleString()} 人`);
    const materials = Object.entries(c.materials);
    if (materials.length) bits.push(`建設資材 ${materials.map(([g, q]) => `${this.goodName(g)} ${formatQuantity(q)} ${this.unitName(g)}`).join("・")}`);
    if (d.coastal) bits.push("海に面したマスのみ");
    if (d.near_capital != null) bits.push(`首都から ${d.near_capital} マス以内`);
    if (d.max_per_island != null) bits.push(`1国 ${this.islandLimit(d)} か所まで`);
    return escapeHtml(bits.join(" ／ ")) + (r.build_hint ? `<br>${escapeHtml(r.build_hint)}` : "");
  }

  /** 探鉱の命令の欄（MI-68）。このマスの地形で探せる資源がなければ空。 */
  exploreForm(terrain) {
    if (!this.orders) return "";
    const goods = (this.exploration.explorable || []).filter((c) => c.terrains.includes(terrain));
    if (!goods.length) return "";
    const options = goods.map((c) => `<option value="${escapeHtml(c.good)}">${escapeHtml(c.name)}</option>`).join("");
    return `
        <form class="actions" data-form="explore">
          <h4>探鉱</h4>
          <label>探す資源 <select name="resource">${options}</select></label>
          <p class="hint">このマスに探鉱隊を置き、まだ島にない鉱業資源を探します（国営・1 度に 1 つ）。賃金と機械・燃料は公共事業費から払い、全力で動いて ${escapeHtml(this.exploration.turns)} ターンで終わります（人手や物が足りない月は遅れます）。島の地質に鉱床があれば資源に加わり、なければその資源はもう探せません。払ったお金は戻りません。</p>
          <button type="submit">命令に追加</button>
        </form>`;
  }

  /** 森の伐採の命令の欄（IN-44）。何も建っていない森のマスだけ。工期・人手・資材は伐採の現場の定義から。 */
  clearForm(terrain) {
    const d = this.defs.facilities.forest_clearing;
    if (!this.orders || !d || !d.terrain.includes(terrain)) return "";
    const c = d.construction || {};
    const goods = Object.entries(c.materials || {})
      .map(([g, q]) => `${this.goodName(g)} ${formatQuantity(q)} ${this.unitName(g)}`)
      .join(gettext("・"));
    const cost = interpolate(
      gettext("工期 %(turns)s ターン ／ 作業員 %(labor)s 人 ／ %(goods)s"),
      { turns: c.turns, labor: (c.labor || 0).toLocaleString(), goods },
      true,
    );
    return `
        <form class="actions" data-form="clear">
          <h4>${escapeHtml(gettext("森の伐採（平地にする）"))}</h4>
          <p class="hint">${escapeHtml(cost)}</p>
          <p class="hint">${escapeHtml(gettext("このマスの木を伐り、根を起こして平地にします（国の工事）。賃金と燃料・機械は公共事業費から払い、人手や物が足りない月は遅れます。伐り出した木材は国の倉庫に入ります。平地になった後は森に戻りません（林業場は建てられなくなり、近くの水力発電所に集まる水も減ります）。"))}</p>
          <button type="submit">${escapeHtml(gettext("命令に追加"))}</button>
        </form>`;
  }

  /** 浅瀬の埋め立ての命令の欄（IN-45）。何も建っていない浅瀬のマスで、島の持ち主にだけ（タイルの API の
   * reclaim）。工期・人手・費用の見込みと、埋め立てられないわけ（あれば、命令に足すボタンは出さない）。 */
  reclaimForm(t) {
    const r = t.reclaim;
    const d = this.defs.facilities.reclamation_site;
    if (!this.orders || !r || !d) return "";
    const goods = Object.entries(d.construction?.materials || {})
      .map(([g, q]) => `${this.goodName(g)} ${q} ${this.unitName(g)}`)
      .join(gettext("・"));
    const cost = interpolate(
      gettext("工期 %(turns)s ターン ／ 作業員 %(labor)s 人 ／ %(goods)s"),
      { turns: r.turns, labor: (r.labor || 0).toLocaleString(), goods },
      true,
    );
    const total = r.gdp_share == null
      ? interpolate(gettext("今の値段と賃金で %(cost)s"), { cost: r.cost }, true)
      : interpolate(
        gettext("今の値段と賃金で %(cost)s（島の 1 年の GDP の %(share)s 倍）"),
        { cost: r.cost, share: r.gdp_share },
        true,
      );
    const action = r.reason
      ? `<p class="warning">${escapeHtml(r.reason)}</p>`
      : `<button type="submit">${escapeHtml(gettext("命令に追加"))}</button>`;
    return `
        <form class="actions" data-form="reclaim">
          <h4>${escapeHtml(gettext("浅瀬の埋め立て（平地にする）"))}</h4>
          <p class="hint">${escapeHtml(cost)}</p>
          <p class="hint">${escapeHtml(total)}</p>
          <p class="hint">${escapeHtml(gettext("陸に上下左右で接した浅瀬を、土砂を運んで平地にします（国の大工事）。賃金と燃料・機械・建材は公共事業費から払い、人手や物が足りない月は遅れます。払ったお金は戻らず、平地になった浅瀬は海に戻りません。埋め立てた土地は塩気があり、畑には向きません。"))}</p>
          ${action}
        </form>`;
  }

  /** 地下建設の数値は定義の hide からだけ読む。API にない間は指定を送らない。 */
  hideField(kind) {
    const w = words();
    const hide = this.defs.facilities[kind]?.hide;
    if (!hide) return ["missile_base", "nuclear_facility"].includes(kind)
      ? `<p class="hint">${escapeHtml(w.hideUnavailable)}</p>` : "";
    return `<label><input type="checkbox" name="hidden" value="true"> ${escapeHtml(w.hide)}</label>
      <p class="hint">${escapeHtml(w.hideHint)} ${escapeHtml(w.hideTurns)}: ${escapeHtml(hide.turns)} ／ ${escapeHtml(w.hideMaterials)}: ${escapeHtml(hide.materials_factor)}</p>`;
  }

  goodName(good) {
    return this.defs.goods[good]?.name || good;
  }

  unitName(good) {
    return this.defs.goods[good]?.unit || "";
  }

  markButtonsHtml() {
    const buttons = Object.entries(MARK_MODES)
      .map(([id, m]) => `<button type="button" data-mark="${id}">${escapeHtml(this.markLabel(id))}</button>`)
      .join("");
    return `<div class="mark-buttons"><span class="hint">地図でマスを選択して出す命令:</span> ${buttons}</div>`;
  }

  /** 地図でマスを選んで出す命令の名前。インフラの工事は、選べる種類（道路・鉄道・上下水道・送電線など）を添える。 */
  markLabel(id) {
    const label = MARK_MODES[id].label;
    if (id !== "infrastructure") return label;
    const names = Object.values(this.defs.infrastructure || {}).map((d) => d.name).filter(Boolean);
    return names.length ? `${label}（${names.join(gettext("・"))}）` : label;
  }

  markingHtml() {
    const m = MARK_MODES[this.mode];
    return `
      <div class="marking">
        <p><strong>${escapeHtml(this.markLabel(this.mode))}</strong>: 地図のマスを押して選択してください（再度押すと解除。${MAX_TILES} マスまで）。</p>
        ${this.mode === "infrastructure" ? this.infraChoiceHtml() : ""}
        <p>選択したマス: ${this.marked.size}</p>
        <button type="button" data-action="mark-done"${this.marked.size ? "" : " disabled"}>命令に追加</button>
        <button type="button" data-action="mark-cancel">取り消し</button>
      </div>`;
  }

  /** インフラの工事の種類を選ぶ欄と、1マスの費用の説明。 */
  infraChoiceHtml() {
    const kinds = this.defs.infrastructure || {};
    const options = Object.entries(kinds)
      .map(([id, d]) => `<option value="${id}"${id === this.infraKind ? " selected" : ""}>${escapeHtml(d.name)}</option>`)
      .join("");
    const d = kinds[this.infraKind];
    const materials = d ? Object.entries(d.materials).map(([g, q]) => `${this.goodName(g)} ${formatQuantity(q)} ${this.unitName(g)}`).join("・") : "";
    const cost = d
      ? `1マスを 0% から 100% にするのに 資材 ${materials || "なし"}、作業員 ${d.labor.toLocaleString()} 人・ターン（工期 ${d.turns} ターン以上）。` +
        "工事の列に並び、公共事業費で失業者を雇って順に工事します。海のマスと整備度 100% のマスは並びません。"
      : "";
    return `
      <label>種類 <select data-infra-kind>${options}</select></label>
      <p class="hint">${escapeHtml(cost)}</p>`;
  }

  // --- 操作 -----------------------------------------------------------------

  handleClick(e) {
    const button = e.target.closest("button");
    if (!button || !(this.el.contains(button) || this.tools?.contains(button))) return;
    if (button.type === "submit") {
      if (button.form?.dataset.order) return;
      e.preventDefault();
      this.submit(button.form);
      return;
    }
    if (button.dataset.mark) {
      this.mode = button.dataset.mark;
      this.marked.clear();
      this.onMarkedChange();
      if (this.mode === "infrastructure" && this.infraKind) this.onInfraKind(this.infraKind);
      this.render();
    } else if (button.dataset.action === "mark-cancel") {
      this.endMarking();
    } else if (button.dataset.action === "mark-done") {
      const tiles = [...this.marked].map((k) => k.split(",").map(Number));
      const m = MARK_MODES[this.mode];
      this.addOrder(m.kind, m.payload(tiles, this.infraKind));
      this.endMarking();
    } else if (button.dataset.action === "demolish") {
      // 戻せない命令なので、命令の列に足すときにサーバーの確かめを聞く（UI-75）
      this.addOrder("demolish", { x: this.tile.x, y: this.tile.y });
    } else if (button.dataset.action === "evict") {
      // 補償つきの立ち退き（W-287）。補償の額と議会は、サーバーの確かめの文で出る
      this.addOrder("evict", { x: this.tile.x, y: this.tile.y });
    }
  }

  handleChange(e) {
    if (e.target.matches("[data-infra-kind]")) {
      this.infraKind = e.target.value;
      this.onInfraKind(this.infraKind);
      this.render();
      return;
    }
    const form = e.target.form;
    if (form?.dataset.form !== "build") return;
    if (e.target.name === "facility") {
      form.querySelector("[data-slot=recipe]").innerHTML = this.recipeSelect(e.target.value);
      form.querySelector("[data-slot=note]").innerHTML = this.noteField(e.target.value);
      form.querySelector("[data-slot=hide]").innerHTML = this.hideField(e.target.value);
    }
    form.querySelector("[data-slot=build-info]").innerHTML = this.buildInfo(form.elements.facility.value, form.elements.recipe?.value);
    this.checkBuild();
  }

  endMarking() {
    this.mode = null;
    if (this.military) this.military.picking = null;
    this.marked.clear();
    this.onMarkedChange();
    this.render();
  }

  submit(form) {
    if (!form.reportValidity()) return; // 入力の決まり（required・min など）を確かめる
    const { x, y } = this.tile;
    const data = new FormData(form);
    const name = String(data.get("name") ?? "").trim();
    if (form.dataset.form === "build") {
      const payload = { facility: data.get("facility"), x, y };
      if (data.get("recipe")) payload.recipe = data.get("recipe");
      if (this.defs.facilities[payload.facility]?.hide && data.get("hidden") === "true") payload.hidden = true;
      if (name) payload.name = name;
      const note = String(data.get("note") ?? "").trim();
      if (note) payload.note = note;
      this.addOrder("build", payload);
    } else if (form.dataset.form === "clear") {
      this.addOrder("clear_forest", { x, y });
    } else if (form.dataset.form === "reclaim") {
      this.addOrder("reclaim", { x, y });
    } else if (form.dataset.form === "explore") {
      this.addOrder("explore", { resource: data.get("resource"), x, y });
    } else if (form.dataset.form === "expand") {
      this.addOrder("build", { facility: data.get("facility"), x, y });
    } else if (form.dataset.form === "crane") {
      this.addOrder("build", { facility: data.get("facility"), x, y, crane: true });
    } else if (form.dataset.form === "shop") {
      const payload = { facility: "shop", x, y };
      if (name) payload.name = name;
      this.addOrder("build", payload);
    } else if (form.dataset.form === "place") {
      if (name) this.addOrder("rename_place", { x, y, name });
    } else if (form.dataset.form === "relocate") {
      const [toX, toY] = String(data.get("target")).split(",").map(Number);
      this.addOrder("force_relocate", { x, y, to_x: toX, to_y: toY, count: Math.round(Number(data.get("count"))) });
    } else if (form.dataset.form === "housing") {
      this.addOrder("build_housing", { x, y, floors: Math.round(Number(data.get("floors"))) });
    }
  }

  /** 命令の列に足し、保存の結果を地図のそばに出す（命令の欄まで見に行かなくてよいように）。 */
  async addOrder(kind, payload) {
    await this.orders.add(kind, payload);
    if (this.notice) this.notice.textContent = this.orders.message;
  }

  buildPayload() {
    const form = this.el.querySelector("[data-form=build]");
    if (!form) return null;
    const data = new FormData(form);
    const payload = { facility: data.get("facility"), x: this.tile.x, y: this.tile.y };
    if (data.get("recipe")) payload.recipe = data.get("recipe");
    if (this.defs.facilities[payload.facility]?.hide && data.get("hidden") === "true") payload.hidden = true;
    const note = String(data.get("note") ?? "").trim();
    if (note) payload.note = note;
    return payload;
  }

  /**
   * 今の島で建てられるかをサーバーに聞き、建てられないなら理由を出す（それでも命令は足せる）。
   * 通勤圏の労働者の数も出し、住民がいなければ工事が進まないことを知らせる。
   */
  async checkBuild() {
    const payload = this.buildPayload();
    if (!payload) return;
    const estimate = this.el.querySelector("[data-slot=build-info]");
    if (estimate) estimate.innerHTML = this.buildInfo(payload.facility, payload.recipe);
    const request = this.request;
    const res = await sendJson(this.el.dataset.checkUrl, "POST", { kind: "build", payload });
    const slot = this.el.querySelector("[data-slot=check]");
    const commuteSlot = this.el.querySelector("[data-slot=commute]");
    if (request !== this.request || !slot) return;
    const commute = res.ok ? res.data.commute : null;
    if (commuteSlot) {
      commuteSlot.textContent = commute
        ? `通勤圏（${commute.radius} マス以内）の労働者 ${commute.labor.toLocaleString()} 人` +
          `（うち就業者 ${commute.employed.toLocaleString()} 人）`
        : "";
    }
    if (res.ok && !res.data.ok) slot.textContent = `現状では建設できません: ${res.data.text}`;
    else if (commute && commute.labor === 0) slot.textContent = "通勤圏に住民がいないため、労働者を雇えず工事も操業も進みません。";
    else {
      // 建てられても、送電網や働き手で止まりそうなら知らせる（確かめの notes）
      const notes = (res.ok && res.data.notes) || [];
      slot.textContent = [...notes, this.inputWarning(payload)].filter(Boolean).join(" ");
    }
  }
}

function idSet(text) {
  return new Set((text || "").split(",").filter(Boolean));
}

function table(rows) {
  const body = rows.map(([k, v]) => `<tr><th>${escapeHtml(k)}</th><td>${escapeHtml(v)}</td></tr>`).join("");
  return `<div class="table-scroll"><table class="info wrap-heads">${body}</table></div>`;
}

/** 銀行の帳簿（直近の統計）と預金金利・破綻。 */
function bankHtml(b) {
  const rows = [];
  if (b.failed != null) {
    const why = b.failed_reason === "liquidity" ? "資金繰りに行き詰まり" : "債務超過で";
    rows.push(["破綻", `${turnDate(b.failed)}に${why}破綻しました（新しい融資と預金の受け入れを止めています）`]);
  }
  if (b.crunch_until != null) {
    rows.push(["融資の停止", `国債の債務不履行で損をしたため、${turnDate(b.crunch_until)}まで新しい融資を止めています（返す元金の借り換えだけ）`]);
  }
  if (b.deposits != null) rows.push(["預金", b.deposits]);
  if (b.loans != null) rows.push(["融資", b.loans]);
  if (b.net_worth != null) rows.push(["自己資本", b.net_worth]);
  if (b.capital_ratio != null) {
    rows.push(["自己資本比率", `${b.capital_ratio || "融資なし"}（規制 ${b.regulatory_ratio} 以上）`]);
  }
  rows.push(["預金金利（年）", b.deposit_rate]);
  if (b.emergency) rows.push(["緊急の貸し出しの上限", b.emergency]);
  const turn = b.turn != null ? ` <small class="heading-date">${escapeHtml(turnDate(b.turn))}</small>` : "";
  return `<h4>銀行の帳簿${turn}</h4>${table(rows)}`;
}

/** 施設の借入（融資ごと）。 */
function loansHtml(loans) {
  const rows = loans.map((l) => {
    const late = l.arrears ? `・返済の遅れ ${l.arrears} 回` : "";
    return [`${l.lender}・${l.purpose}`, `${l.balance}（年利 ${l.rate}${late}）`];
  });
  return `<h4>借入</h4>${table(rows)}`;
}

/** 工期の書き方。ターン数は、資材と人手がそろったときの長さ（足りない間は工事が進まないので、輸入を待つと
 * ずっと長くなる。掲示板 t/25 #194）。 */
function buildTime(turns) {
  return interpolate(gettext("工期 %(turns)s ターン（資材と人手がそろった場合）"), { turns }, true);
}

function goodsText(list) {
  return list.map((g) => `${g.name} ${formatQuantity(g.amount)}${g.unit ? ` ${g.unit}` : ""}`).join("、");
}
