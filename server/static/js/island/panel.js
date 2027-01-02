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
  infrastructure: { label: () => pgettext("地図の命令", "インフラの工事"), kind: "build_infrastructure", payload: (tiles, kind) => ({ kind, tiles }) },
  no_dev_on: { label: () => gettext("開発禁止区域の指定"), kind: "set_no_development", payload: (tiles) => ({ tiles, value: true }) },
  no_dev_off: { label: () => gettext("開発禁止区域の解除"), kind: "set_no_development", payload: (tiles) => ({ tiles, value: false }) },
  zone_industrial: { label: () => gettext("工業団地の指定"), kind: "set_zone", payload: (tiles) => ({ zone: "industrial", tiles }) },
  zone_office: { label: () => gettext("オフィス街の指定"), kind: "set_zone", payload: (tiles) => ({ zone: "office", tiles }) },
  zone_commercial: { label: () => gettext("商業地の指定"), kind: "set_zone", payload: (tiles) => ({ zone: "commercial", tiles }) },
  zone_none: { label: () => gettext("区域の指定の解除"), kind: "set_zone", payload: (tiles) => ({ zone: "none", tiles }) },
};

// 気候で使えない作り方に付ける注記（寒冷の島の綿・嗜好品など）
const climateNote = () => gettext("この気候では使えない");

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
      parts.push(`<p class="muted">${escapeHtml(gettext("マスを選択すると、ここに詳細が表示されます。"))}</p>`);
    } else if (!this.info) {
      parts.push(`<p class="muted">${escapeHtml(gettext("読み込み中…"))}</p>`);
    } else if (this.info.error) {
      parts.push(`<p class="error">${escapeHtml(gettext("マスの情報を取得できませんでした。"))}</p>`);
    } else {
      // 建物があれば建物（名前・種類・所有・収支…）を先に、地名・地形などマスの中身はその後に
      // （2026-12-06 本人「最初に地形の名前、後地名。そうじゃなくて最初に建物の名前が出るように」）
      if (this.info.facility) parts.push(this.facilityHtml(this.info.facility, this.info.facility_water, this.info.facility_health));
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
    if (this.orders && this.info) this.checkBuild();
  }

  tileHtml(t) {
    const rows = [[gettext("地形"), t.terrain_name]];
    if (t.place) rows.unshift([gettext("地名"), t.place]);
    if (t.capital) rows.unshift([gettext("首都"), t.capital_name || gettext("（名称なし）")]);
    if (t.population) rows.push([gettext("人口"), people(t.population)]);
    if (t.employed) rows.push([gettext("就業者"), people(t.employed)]);
    if (t.happiness != null && t.population) rows.push([gettext("幸福度"), Math.round(t.happiness)]);
    if (t.power != null && t.population) rows.push([gettext("電力充足率"), `${Math.round(t.power / 10)}%`]);
    if (t.pollution) rows.push([gettext("汚染度"), t.pollution]);
    if (t.fertility != null) rows.push([gettext("肥沃度"), t.fertility.toFixed(2)]);
    if (t.water) {
      // 山のマスに水力発電所を建てたときの出力の見込み（周りの山と森の水を、近くの水力発電所と分け合った量）
      const w = t.water;
      const output = w.buildable
        ? interpolate(gettext("全力の %(percent)s%"), { percent: w.percent }, true)
        : interpolate(gettext("全力の %(percent)s%（%(min)s% に届かないので建てられません）"), { percent: w.percent, min: w.min }, true);
      rows.push([interpolate(gettext("%(kind)sの見込み"), { kind: w.kind_name }, true), output]);
    }
    for (const i of t.infra || []) {
      const level = i.keep > i.level
        ? interpolate(gettext("%(level)s%（維持の目標 %(keep)s%）"), { level: i.level, keep: i.keep }, true)
        : `${i.level}%`;
      const power = this.defs.infrastructure?.[i.kind]?.role === "power";
      const status = !power ? level : t.power_line
        ? interpolate(gettext("%(level)s・電力を通します"), { level }, true)
        : interpolate(gettext("%(level)s・電力を通すには整備度が足りません"), { level }, true);
      rows.push([interpolate(gettext("%(name)sの整備度"), { name: i.name }, true), status]);
    }
    if (t.power_line && !t.infra?.length) rows.push([gettext("送電線"), gettext("あり")]);
    if (t.works?.length) {
      const list = t.works.map((w) => interpolate(gettext("%(name)s（%(position)s 番目）"),
        { name: w.name, position: w.position }, true)).join(gettext("、"));
      rows.push([gettext("インフラの工事"), interpolate(
        ngettext("%(list)s ／ 列は全 %(count)s マス", "%(list)s ／ 列は全 %(count)s マス", t.works_total),
        { list, count: t.works_total },
        true,
      )]);
      if (t.works_why) rows.push([gettext("工事の状況"), t.works_why]);
    }
    if (t.zone === "no_development") rows.push([gettext("開発"), gettext("禁止区域（町が形成されません）")]);
    if (t.zone === "industrial") rows.push([gettext("区域"), gettext("工業団地（民営の工場が採算を見て建ちます）")]);
    if (t.zone === "office") {
      // 企業向けサービスの事業所（設計書 17）は、切り替えが入の世界の定義にだけある
      const office = this.defs.facilities?.service_office;
      rows.push([gettext("区域"), office
        ? interpolate(gettext("オフィス街（銀行・商社・証券取引所・%(office)sが建ちます）"), { office: office.name }, true)
        : gettext("オフィス街（銀行・商社・証券取引所が建ちます）")]);
    }
    if (t.zone === "commercial") rows.push([gettext("区域"), gettext("商業地（企業が採算を見て百貨店を建てます）")]);
    if (t.capital_buildings?.length) rows.push([gettext("首都の建物"), t.capital_buildings.join(gettext("・"))]);
    const title = t.capital
      ? interpolate(gettext("首都 %(name)s（%(x)s, %(y)s）"), { name: t.capital_name || "", x: t.x, y: t.y }, true)
      : `(${t.x}, ${t.y})`;
    return `<h3>${escapeHtml(title)}</h3>${table(rows)}`;
  }

  facilityHtml(f, water, care) {
    if (f.level_name) {
      // 町（住宅地）には名前を付けない。段階と、次の段階に育つのに要る資源を出す
      const rows = [[gettext("段階"), f.level_name], [gettext("居住上限"), people(f.capacity)]];
      // 住まいの広さ（W-201）: 延べ床と、住む人の1人あたりの広さ・望む広さ
      if (f.floor_m2 != null) rows.push([gettext("延べ床"), `${f.floor_m2.toLocaleString()} ㎡`]);
      if (f.space != null) rows.push([gettext("1人あたりの広さ"), interpolate(
        gettext("%(space)s ㎡（住む人の望みは %(wanted)s ㎡）"),
        { space: f.space, wanted: f.space_wanted },
        true,
      )]);
      // 国の床（公営住宅。W-190・W-202）と、命令の工事の目標
      if (f.public_floor) rows.push([gettext("国の床"), interpolate(
        gettext("%(area)s ㎡（家賃を国庫に払います）"),
        { area: (f.public_floor * f.floor_m2 / f.capacity).toLocaleString() },
        true,
      )]);
      if (f.housing_work) rows.push([gettext("国の住宅の工事"), interpolate(
        ngettext("目標の床 %(count)s 人分まで、資材が買えた分だけ少しずつ足します", "目標の床 %(count)s 人分まで、資材が買えた分だけ少しずつ足します", f.housing_work),
        { count: f.housing_work.toLocaleString() },
        true,
      )]);
      if (f.housing_work_why) rows.push([gettext("工事が待つ理由"), f.housing_work_why]);
      // 町の商店（回7）: 町の段階ごとに建てられる数が決まる
      if (f.shop_slots != null) rows.push([gettext("商店"), interpolate(
        ngettext("%(shops)s / %(count)s 軒", "%(shops)s / %(count)s 軒", f.shop_slots),
        { shops: (f.shops || 0).toLocaleString(), count: f.shop_slots.toLocaleString() },
        true,
      )]);
      if (f.next_level_name) {
        const need = f.next_materials?.length ? goodsText(f.next_materials) : gettext("なし");
        rows.push([interpolate(gettext("%(level)sへの発展に必要な資源"), { level: f.next_level_name }, true), need]);
      }
      return `<h3>${escapeHtml(f.level_name)}</h3>${table(rows)}`;
    }
    const rows = [[gettext("種類"), f.kind_name], [gettext("所有"),
      interpolate(gettext("%(owner)s・%(accounting)s"), { owner: f.owner_name, accounting: f.accounting_name }, true)]];
    if (f.firm_name) rows.push([gettext("企業"), f.firm_name]);
    // 規模（段6 A3）と、小さく建てた施設の大きさ（FM-85）。文はサーバーが作る（施設のページと同じ。UI-125）
    if (f.size_text) rows.push([gettext("規模"), f.size_text]);
    // 建て増し・クレーンの工事の進み（公開世界 #31/21）
    if (f.works && f.works.length) rows.push([f.works_label, f.works.join(gettext("／"))]);
    // 農場などの段階（W-190・W-208）: 手作業・機械化・近代化。同じマスに同じ施設を建てると次の段階への工事になる
    if (f.grade_name) {
      rows.push([gettext("段階"), f.grade_name]);
      if (f.machines != null) {
        const pct = Math.round(f.machines * 100);
        let machines = `${pct}%`;
        if (f.machines_by_use) {
          machines = interpolate(gettext("%(pct)s%（使う分だけそろえています）"), { pct }, true);
        } else if (f.machines < 1) {
          machines = interpolate(gettext("%(pct)s%（傷んだ分は手作業に戻ります）"), { pct }, true);
        }
        rows.push([gettext("機械"), machines]);
      }
      if (f.grade_next && f.built) rows.push([
        interpolate(gettext("%(grade)sへの工事"), { grade: f.grade_next.name }, true),
        interpolate(gettext("%(materials)s・%(time)s・同じマスに同じ施設を建てる命令"),
          { materials: goodsText(f.grade_next.materials), time: buildTime(f.grade_next.turns) }, true),
      ]);
    }
    if (f.recipe_name) rows.push([recipeWords().method, recipeLabel(f.recipe,
      this.defs.facilities[f.kind]?.recipes?.[f.recipe], f.recipe_name)]);
    if (!f.built) {
      if (f.private_site) rows.push([gettext("建設"), gettext("民間の資本が自分の資金で建設中")]);
      if (f.site_work) rows.push([gettext("造成"), gettext("工業団地の外の空き地を造成して建てています（工期・人手・資材が多くかかります）")]);
      rows.push([gettext("建設進捗"), interpolate(
        ngettext("%(pct)s（資材と人手がそろえば工期 %(turns)s ターン）", "%(pct)s（資材と人手がそろえば工期 %(turns)s ターン）", f.turns),
        { pct: `${Math.round(f.progress * 100)}%`, turns: f.turns }, true)]);
      rows.push([gettext("建設労働者"), staffing(f.workers, f.workers_needed)]);
      if (f.materials.length) rows.push([gettext("建設資材"), goodsText(f.materials)]);
      if (f.material_estimate != null) {
        rows.push([gettext("見積り（着工時の資材費）"), f.material_estimate.toLocaleString()]);
        rows.push([gettext("今の値段での残りの費用（資材費）"), f.remaining_material_cost.toLocaleString()]);
      }
    } else if (f.workers_needed != null && !f.monument) {
      rows.push([gettext("従業者"), staffing(f.workers, f.workers_needed)]);
      if (f.operating_rate != null) rows.push([gettext("稼働率"), `${Math.round(f.operating_rate * 100)}%`]);
      // 水力発電所（W-148・W-154・UI-127）: 今月の水・ダムの湖・この先 1 年の見込み。行の文は施設の
      // ページと同じ（server/web/hydro.py）。出る分は今月の水、場所は年の平均で、掛けた数にはならない
      for (const r of water?.rows || []) rows.push([r.label, r.text]);
      // 病院（UI-145）: 受け持てる人数・届く範囲に住む人・医療の届いた人（文は施設のページと同じ。
      // server/web/hospitals.py）
      for (const r of care?.rows || []) rows.push([r.label, r.text]);
      // 設備の傷み（回6）: 傷んだ分は作れない。割合は 100 未満を切り捨て（99.7% が四捨五入で
      // 「100%（傷んだ分は作れません）」と出るのを防ぐ。施設のページの _pct と同じ決まり）
      if (f.equipment != null) {
        const pct = f.equipment * 100;
        const value = pct < 100 ? Math.floor(pct + 1e-9) : Math.round(pct);
        rows.push([gettext("設備"), f.equipment < 1
          ? interpolate(gettext("%(pct)s%（傷んだ分は作れません）"), { pct: value }, true) : `${value}%`]);
      }
      // 傷んだ設備を直すのに要る資材（UI-124。持ち主だけ。文は施設のページと同じ）
      if (f.equipment_repair) rows.push([gettext("設備を直す資材"), f.equipment_repair.text]);
      // 企業向けサービス（設計書 17）: 買った設備の保守と、事業所の売れ行き（持ち主だけ。文は施設のページと同じ）
      if (f.upkeep) rows.push([gettext("設備の保守"), f.upkeep.text]);
      if (f.office) rows.push([gettext("サービスの売れ行き"), f.office.text]);
      if (f.wage != null) rows.push([gettext("賃金（1人1ターン）"), f.wage.toLocaleString()]);
      // 土木業者（W-270）: 受けた工事・届けた工事・全力（直営の作業員の人数に直した単位）と単価
      if (f.contract) {
        const c = f.contract;
        rows.push([gettext("受けた工事"), interpolate(
          gettext("維持 %(upkeep)s・新しい工事 %(build)s（届けた %(delivered)s / 全力 %(full)s。直営の作業員の人数に直して）"),
          {
            upkeep: c.upkeep.toLocaleString(), build: c.build.toLocaleString(),
            delivered: c.delivered.toLocaleString(), full: c.full.toLocaleString(),
          },
          true,
        )]);
        rows.push([gettext("工事の単価"), c.treasury ? gettext("国庫直轄（代金のやり取りはなく、賃金を公共事業費から払います）")
          : interpolate(
            gettext("%(price)s（予定価格 %(ceiling)s。直営の作業員1人・1ターン分あたり）"),
            { price: c.price.toLocaleString(), ceiling: c.ceiling.toLocaleString() },
            true,
          )]);
        if (c.machines) rows.push([gettext("重機"), interpolate(
          ngettext("%(count)s 台（このターン動いた %(working)s 台）", "%(count)s 台（このターン動いた %(working)s 台）", c.machines),
          { count: c.machines.toLocaleString(), working: c.machines_working.toLocaleString() },
          true,
        )]);
      }
      if (f.engineers_needed) {
        rows.push([gettext("うち技術者"), f.engineers_wanted !== f.engineers_needed
          ? interpolate(
            ngettext("%(workers)s / %(count)s 人（技術者の席 %(seats)s）", "%(workers)s / %(count)s 人（技術者の席 %(seats)s）", f.engineers_needed),
            { workers: f.engineers.toLocaleString(), count: f.engineers_needed.toLocaleString(), seats: f.engineers_wanted.toLocaleString() },
            true,
          )
          : staffing(f.engineers, f.engineers_needed)]);
      }
      if (f.engineer_wage != null) rows.push([gettext("技術者の賃金（1人1ターン）"), f.engineer_wage.toLocaleString()]);
      if (f.engineers_general) rows.push([gettext("一般の仕事に就いた技術者"), people(f.engineers_general)]);
      if (f.education) rows.push([gettext("教育"), f.education]);
      if (f.inputs?.length) rows.push([gettext("投入（1ターン）"), goodsText(f.inputs)]);
      // 製鉄所が鉄くずを混ぜているとき（FM-88）: 投入に鉄くずが加わり、ほかの原料と人手が減るわけ
      if (f.mixing) rows.push([f.mixing.label, f.mixing.text]);
      if (f.outputs?.length) rows.push([gettext("産出（1ターン）"), goodsText(f.outputs)]);
      // 畑を作り替えている途中: 前の作物の畑（要る原料）と、蒔いて育てている畑（収穫の始まる月）
      if (f.transition) {
        const prefix = gettext("作り替えの途中: ");
        const text = f.transition.text;
        rows.push([gettext("作付けの切り替え"), text.startsWith(prefix) ? text.slice(prefix.length) : text]);
      }
    }
    if (f.priority != null) rows.push([gettext("優先度"), f.priority_changed
      ? interpolate(gettext("%(priority)s（変更済み）"), { priority: f.priority }, true) : f.priority]);
    // 命令で出した切り替えと補助金（命令の欄は施設のページ。UI-78）
    if (f.recipe_next_name) rows.push([recipeWords().change, recipeWords().next.replace("{name}", f.recipe_next_name)]);
    if (f.subsidies?.length) rows.push([gettext("補助金"), f.subsidies.join(gettext("、"))]);
    if (f.status_text) rows.push([gettext("状態"), f.status_text]);
    // 生産調整中・生産停止中は、わけと一緒に打てる手を下の欄に出す（W-250）
    if (f.hint && !f.slowdown) rows.push([gettext("できること"), f.hint]);
    if (f.halted_until != null) rows.push([gettext("停止期間"), interpolate(gettext("%(date)sまで"), { date: turnDate(f.halted_until) }, true)]);
    // 国の休止（FM-102。見出しも文もサーバーが作る）
    if (f.paused) rows.push([f.paused.label, f.paused.text]);
    if (f.closing != null) {
      const c = f.closing_sale;
      const date = turnDate(f.closing);
      rows.push([gettext("閉鎖"), c
        ? interpolate(gettext("%(date)sから閉鎖中。居抜きで売りに出しています（売り値 %(price)s）。%(until)sまでに売れなければ借入を返してマスを空けます"),
          { date, price: c.price, until: turnDate(c.until) }, true)
        : interpolate(gettext("%(date)sから閉鎖中。在庫を売っています"), { date }, true)]);
    }
    if (f.foreclosed) {
      const s = f.foreclosed;
      let message;
      if (s.running) {
        message = s.next_cut != null
          ? gettext("%(bank)sが管財人として動かしながら売りに出しています。売り値 %(price)s（売れなければ%(date)sに下げます）。売れないまま動かない・赤字・設備の傷みが続けば取り壊します")
          : gettext("%(bank)sが管財人として動かしながら売りに出しています。売り値 %(price)s（売り値は下限です）。売れないまま動かない・赤字・設備の傷みが続けば取り壊します");
      } else {
        message = s.next_cut != null
          ? gettext("%(bank)sが止めたまま売りに出しています。売り値 %(price)s（売れなければ%(date)sに下げます）。売れないまま動かない・赤字・設備の傷みが続けば取り壊します")
          : gettext("%(bank)sが止めたまま売りに出しています。売り値 %(price)s（売り値は下限です）。売れないまま動かない・赤字・設備の傷みが続けば取り壊します");
      }
      rows.push([gettext("管財人"), interpolate(message, { bank: s.bank, price: s.price, date: turnDate(s.next_cut) }, true)]);
      // 期限と取り壊す時（歯止めが入の世界だけ。文はサーバーが作る）
      for (const note of s.notes || []) rows.push([note.label, note.text]);
    }
    if (f.stock.length) rows.push([gettext("施設在庫"), goodsText(f.stock)]);
    for (const fuel of f.fuel_reserves || []) {
      const amount = formatQuantity(fuel.amount);
      const unit = fuel.unit;
      const months = fuel.months?.toFixed(1);
      const stock = months == null
        ? interpolate(
          gettext("%(amount)s %(unit)s（使用量未観測）"),
          { amount, unit },
          true,
        )
        : interpolate(
          ngettext("%(amount)s %(unit)s（約 %(count)s か月分）", "%(amount)s %(unit)s（約 %(count)s か月分）", Number(months)),
          { amount, unit, count: months },
          true,
        );
      const target = interpolate(
        ngettext("目標 %(amount)s %(unit)s（使う見込みの %(count)s か月分）", "目標 %(amount)s %(unit)s（使う見込みの %(count)s か月分）", fuel.target_months),
        { amount: formatQuantity(fuel.target_amount), unit, count: fuel.target_months },
        true,
      );
      rows.push([interpolate(
        gettext("%(name)sの備え"),
        { name: fuel.name },
        true,
      ), interpolate(gettext("%(stock)s。%(target)s"), { stock, target }, true)]);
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
    const text = this.orders ? gettext("施設のページで命令を出す") : gettext("施設のページを開く");
    return `<p class="facility-page-link"><a href="${escapeHtml(url)}">${text}</a></p>`;
  }

  /** 命令の欄の、施設のページで出す命令の案内（地図に残るのは建設・建て増し・地名など場所の命令）。 */
  facilityPageNote(f) {
    const url = this.facilityUrl(f);
    if (!url) return "";
    return `<p class="hint facility-page-note">${escapeHtml(gettext("優先度・生産方式・会計方式・国有化と民営化・補助金・施設名・撤去など、この施設への命令は施設のページで出します。"))}
      <a href="${escapeHtml(url)}#actions">${escapeHtml(gettext("施設のページで命令を出す"))}</a></p>`;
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
    return `<label>${escapeHtml(gettext("碑文に足す文（2 行まで・1 行 40 字まで。空欄なら自動の碑文だけ）"))}<br>
      <textarea name="note" rows="2" maxlength="81" class="wide"></textarea></label>`;
  }

  /** 施設の収支（直近のターンの内訳と、直近の数ターンの損益の合計）と預金。 */
  booksHtml(b) {
    if (!b) return "";
    const rows = b.rows.map((r) => [r.label, r.text]);
    // 売上の無い国の施設（役所・学校など）は損益の代わりにかかった費用（国の予算でまかなう）
    const totalLabel = b.budget
      ? interpolate(ngettext("かかった費用（直近 %(turns)s ターンの合計）", "かかった費用（直近 %(turns)s ターンの合計）", b.turns), { turns: b.turns }, true)
      : interpolate(ngettext("損益（直近 %(turns)s ターンの合計）", "損益（直近 %(turns)s ターンの合計）", b.turns), { turns: b.turns }, true);
    rows.push([totalLabel, b.profit_total]);
    if (b.deposit != null) rows.push([b.deposit_label || gettext("預金"), b.deposit]);
    if (b.debt) rows.push([gettext("借入"), b.debt]);
    const heading = b.profit < 0 && !b.budget ? gettext("収支（赤字）") : gettext("収支");
    return `<h4>${escapeHtml(heading)} <small class="heading-date">${escapeHtml(turnDate(b.turn))}</small></h4>${table(rows)}`;
  }

  actionsHtml(t) {
    const placeForm = t.place
      ? `
        <form class="actions" data-form="place">
          <h4>${escapeHtml(interpolate(gettext("地名の変更（この区画: %(place)s）"), { place: t.place }, true))}</h4>
          <input name="name" maxlength="16" required placeholder="${escapeHtml(gettext("新しい地名"))}">
          <button type="submit">${escapeHtml(gettext("命令に追加"))}</button>
        </form>`
      : "";
    const f = t.facility;
    if (!f) {
      if (!this.defs.terrain[t.terrain]?.land) return this.reclaimForm(t);
      const choices = this.buildChoices(t.terrain);
      if (!choices.length) return `<p class="muted">${escapeHtml(gettext("この地形に建設できる施設はありません。"))}</p>${this.exploreForm(t.terrain)}${this.clearForm(t.terrain)}${placeForm}`;
      const options = choices
        .map(([id, d]) => {
          const note = this.facilityNote(id, d);
          return `<option value="${id}">${escapeHtml(d.name)}${note ? escapeHtml(interpolate(gettext("（%(note)s）"), { note }, true)) : ""}</option>`;
        })
        .join("");
      return `
        <form class="actions" data-form="build">
          <h4>${escapeHtml(gettext("建設"))}</h4>
          <label>${escapeHtml(gettext("施設"))} <select name="facility">${options}</select></label>
          <div data-slot="recipe">${this.recipeSelect(choices[0][0])}</div>
          <label>${escapeHtml(gettext("名称（空欄なら自動）"))} <input name="name" maxlength="32"></label>
          <span data-slot="note">${this.noteField(choices[0][0])}</span>
          <div data-slot="hide">${this.hideField(choices[0][0])}</div>
          <p class="hint" data-slot="build-info">${this.buildInfo(choices[0][0])}</p>
          <p class="hint" data-slot="commute"></p>
          <p class="warning" data-slot="check" aria-live="polite"></p>
          <button type="submit">${escapeHtml(gettext("命令に追加"))}</button>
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
          <h4>${escapeHtml(interpolate(
            ngettext("商店の建設（この町に %(shops)s / %(count)s 軒）", "商店の建設（この町に %(shops)s / %(count)s 軒）", f.shop_slots),
            { shops: (f.shops || 0).toLocaleString(), count: f.shop_slots.toLocaleString() },
            true,
          ))}</h4>
          <label>${escapeHtml(gettext("名称（空欄なら自動）"))} <input name="name" maxlength="32"></label>
          ${full ? `<p class="warning">${escapeHtml(gettext("この町には、もう商店が入りません（町が育つと増えます）。"))}</p>` : ""}
          <button type="submit">${escapeHtml(gettext("命令に追加"))}</button>
        </form>`);
    }
    if (f.expand) {
      // 同じマスに同じ施設を建てる命令（build）: 農場は次の段階への工事、ほかは規模を上げる建て増し
      // できない時はわけだけ、できる時は新しく建てる時と同じ確かめ（checkBuild）を出す
      const e = f.expand;
      const cost = interpolate(gettext("資材 %(materials)s・%(time)s"), { materials: goodsText(e.materials), time: buildTime(e.turns) }, true);
      const checked = '<p class="hint" data-slot="commute"></p><p class="warning" data-slot="check" aria-live="polite"></p>';
      parts.push(`
        <form class="actions" data-form="expand"${e.problem ? "" : " data-check"}>
          <h4>${escapeHtml(e.label)}</h4>
          <input type="hidden" name="facility" value="${escapeHtml(e.facility)}">
          <p class="hint">${escapeHtml(cost)}</p>
          ${e.problem ? `<p class="warning">${escapeHtml(interpolate(gettext("現状では建設できません: %(reason)s"), { reason: e.problem }, true))}</p>` : checked}
          <button type="submit">${escapeHtml(gettext("命令に追加"))}</button>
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
      parts.push(`<p class="actions"><button type="button" data-action="demolish">${escapeHtml(gettext("撤去（命令に追加）"))}</button></p>`);
    }
    if (!isHousing) parts.push(this.facilityPageNote(f));
    parts.push(placeForm);
    return parts.join("");
  }

  /** 国の住宅を建てる（命令 build_housing。W-190・W-202）。町のマスか、町を置ける空いた平地に。 */
  housingForm(f) {
    const heading = f ? gettext("国の住宅を建てる（床を足す）") : gettext("町を置く（国の住宅）");
    return `
      <form class="actions" data-form="housing">
        <h4>${heading}</h4>
        <p class="hint">${escapeHtml(gettext("国が住宅費の予算で資材を市場で買い、毎月少しずつ床を足します。住む人は国の床の家賃を国庫に払います。通勤圏に空いた平地があっても、高層の段階まで育てられます。"))}</p>
        <label>${escapeHtml(gettext("足す床（最低の広さで住める人数）"))} <input name="floors" type="number" min="1" step="1" required></label>
        <button type="submit">${escapeHtml(gettext("命令に追加"))}</button>
      </form>`;
  }

  /** 強制移住（命令 force_relocate。W-286）。権威主義・全体主義の国で、過密の町の人を指した町へ移す。 */
  relocateForm(f) {
    const towns = (this.map.facilities || [])
      .filter((g) => g.kind === this.defs.housing && !(g.x === this.tile.x && g.y === this.tile.y))
      .map((g) => `<option value="${g.x},${g.y}">${escapeHtml(this.defs.settlements?.[g.level]?.name || gettext("町"))} (${g.x}, ${g.y})</option>`)
      .join("");
    if (!towns) return "";
    return `
      <form class="actions" data-form="relocate">
        <h4>${escapeHtml(interpolate(
          ngettext("強制移住（住める数を超えた %(count)s 人まで）", "強制移住（住める数を超えた %(count)s 人まで）", f.crowded),
          { count: f.crowded.toLocaleString() },
          true,
        ))}</h4>
        <p class="hint">${escapeHtml(gettext("国が運ぶ費用を国庫から運送業に払い、指した町へ移します。移る月は働かず、1 年のあいだ政情の目標が下がります。着いた町が住める数を超えれば、そこが過密になります。空きのある町へは、命じなくても人が自分で移ります。"))}</p>
        <label>${escapeHtml(gettext("移す先"))} <select name="target">${towns}</select></label>
        <label>${escapeHtml(gettext("人数"))} <input name="count" type="number" min="1" max="${f.crowded}" step="1" value="${f.crowded}" required></label>
        <button type="submit">${escapeHtml(gettext("命令に追加"))}</button>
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
    if (resource && !this.resources.has(resource)) return gettext("地下資源なし");
    if (key && this.climateUnusable?.has(key)) return climateNote();
    if (this.producible && Object.keys(recipe.inputs).some((g) => !this.producible.has(g))) return gettext("原料は輸入が必要");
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
    if (d.max_per_island != null && this.facilityCount(id) >= this.islandLimit(d)) return gettext("上限に達しています");
    const problems = Object.entries(d.recipes).map(([rid, r]) => this.recipeProblem(r, `${id}:${rid}`));
    if (problems.some((p) => !p)) return "";
    for (const why of [gettext("原料は輸入が必要"), climateNote()]) if (problems.includes(why)) return why;
    return gettext("地下資源なし");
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
        return `<option value="${escapeHtml(id)}"${selected}>${escapeHtml(recipeLabel(id, r))}${problem ? escapeHtml(interpolate(gettext("（%(note)s）"), { note: problem }, true)) : ""}</option>`;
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
    const names = missing.map((g) => this.goodName(g)).join(gettext("・"));
    return interpolate(gettext("原料の%(names)sは国内では作れず、輸入が必要です。貿易での入手先・外貨・船と港を確かめてください。国内で作れないことだけでは、操業できないとは限りません。"), { names }, true);
  }

  buildInfo(facility, recipe) {
    const d = this.defs.facilities[facility];
    if (!d) return "";
    const r = d.recipes?.[recipe] || Object.values(d.recipes || {})[0] || {};
    // 段階の作り方の農場は、その段階までの工事を足した工期と資材（W-257）
    const c = { ...d.construction, ...(r.construction || {}) };
    const bits = [buildTime(c.turns)];
    if (c.labor) bits.push(interpolate(ngettext("建設労働者 %(count)s 人", "建設労働者 %(count)s 人", c.labor), { count: c.labor.toLocaleString() }, true));
    if (!d.monument) {
      const workers = r.workers ?? d.workers;
      bits.push(interpolate(ngettext("完成後の従業者 %(count)s 人", "完成後の従業者 %(count)s 人", workers), { count: workers.toLocaleString() }, true));
    }
    const materials = Object.entries(c.materials);
    if (materials.length) {
      const goods = materials.map(([g, q]) => `${this.goodName(g)} ${formatQuantity(q)} ${this.unitName(g)}`).join(gettext("・"));
      bits.push(interpolate(gettext("建設資材 %(goods)s"), { goods }, true));
    }
    // 病院（PO-76）: 受け持てる人数と届く範囲
    if (d.health) bits.push(interpolate(gettext("%(radius)s マスまでの %(people)s 人に医療を届けられます"), { radius: d.health.radius, people: d.health.capacity.toLocaleString() }, true));
    if (d.coastal) bits.push(gettext("海に面したマスのみ"));
    if (d.near_capital != null) bits.push(interpolate(ngettext("首都から %(count)s マス以内", "首都から %(count)s マス以内", d.near_capital), { count: d.near_capital }, true));
    if (d.max_per_island != null) {
      const count = this.islandLimit(d);
      bits.push(interpolate(ngettext("1国 %(count)s か所まで", "1国 %(count)s か所まで", count), { count }, true));
    }
    return escapeHtml(bits.join(gettext(" ／ "))) + (r.build_hint ? `<br>${escapeHtml(r.build_hint)}` : "");
  }

  /** 探鉱の命令の欄（MI-68）。このマスの地形で探せる資源がなければ空。 */
  exploreForm(terrain) {
    if (!this.orders) return "";
    const goods = (this.exploration.explorable || []).filter((c) => c.terrains.includes(terrain));
    if (!goods.length) return "";
    const options = goods.map((c) => `<option value="${escapeHtml(c.good)}">${escapeHtml(c.name)}</option>`).join("");
    const description = interpolate(
      ngettext(
        "このマスに探鉱隊を置き、まだ島にない鉱業資源を探します（国営・1 度に 1 つ）。賃金と機械・燃料は公共事業費から払い、全力で動いて %(turns)s ターンで終わります（人手や物が足りない月は遅れます）。島の地質に鉱床があれば資源に加わり、なければその資源はもう探せません。払ったお金は戻りません。",
        "このマスに探鉱隊を置き、まだ島にない鉱業資源を探します（国営・1 度に 1 つ）。賃金と機械・燃料は公共事業費から払い、全力で動いて %(turns)s ターンで終わります（人手や物が足りない月は遅れます）。島の地質に鉱床があれば資源に加わり、なければその資源はもう探せません。払ったお金は戻りません。",
        this.exploration.turns,
      ),
      { turns: this.exploration.turns },
      true,
    );
    return `
        <form class="actions" data-form="explore">
          <h4>${escapeHtml(gettext("探鉱"))}</h4>
          <label>${escapeHtml(gettext("探す資源"))} <select name="resource">${options}</select></label>
          <p class="hint">${escapeHtml(description)}</p>
          <button type="submit">${escapeHtml(gettext("命令に追加"))}</button>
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
    const cost = workCost(c.turns, c.labor || 0, goods);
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
    const cost = workCost(r.turns, r.labor || 0, goods);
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
      <p class="hint">${escapeHtml(w.hideHint)} ${escapeHtml(w.hideTurns)}: ${escapeHtml(hide.turns)}${gettext(" ／ ")}${escapeHtml(w.hideMaterials)}: ${escapeHtml(hide.materials_factor)}</p>`;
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
    return `<div class="mark-buttons"><span class="hint">${escapeHtml(gettext("地図でマスを選択して出す命令:"))}</span> ${buttons}</div>`;
  }

  /** 地図でマスを選んで出す命令の名前。インフラの工事は、選べる種類（道路・鉄道・上下水道・送電線など）を添える。 */
  markLabel(id) {
    const label = MARK_MODES[id].label();
    if (id !== "infrastructure") return label;
    const names = Object.values(this.defs.infrastructure || {}).map((d) => d.name).filter(Boolean);
    return names.length ? interpolate(gettext("%(label)s（%(names)s）"), { label, names: names.join(gettext("・")) }, true) : label;
  }

  markingHtml() {
    return `
      <div class="marking">
        <p><strong>${escapeHtml(this.markLabel(this.mode))}</strong>: ${escapeHtml(interpolate(
          ngettext("地図のマスを押して選択してください（再度押すと解除。%(count)s マスまで）。", "地図のマスを押して選択してください（再度押すと解除。%(count)s マスまで）。", MAX_TILES),
          { count: MAX_TILES },
          true,
        ))}</p>
        ${this.mode === "infrastructure" ? this.infraChoiceHtml() : ""}
        <p>${escapeHtml(interpolate(gettext("選択したマス: %(count)s"), { count: this.marked.size }, true))}</p>
        <button type="button" data-action="mark-done"${this.marked.size ? "" : " disabled"}>${escapeHtml(gettext("命令に追加"))}</button>
        <button type="button" data-action="mark-cancel">${escapeHtml(gettext("取り消し"))}</button>
      </div>`;
  }

  /** インフラの工事の種類を選ぶ欄と、1マスの費用の説明。 */
  infraChoiceHtml() {
    const kinds = this.defs.infrastructure || {};
    const options = Object.entries(kinds)
      .map(([id, d]) => `<option value="${id}"${id === this.infraKind ? " selected" : ""}>${escapeHtml(d.name)}</option>`)
      .join("");
    const d = kinds[this.infraKind];
    const materials = d ? Object.entries(d.materials).map(([g, q]) => `${this.goodName(g)} ${formatQuantity(q)} ${this.unitName(g)}`).join(gettext("・")) : "";
    const cost = d
      ? interpolate(
        ngettext(
          "1マスを 0% から 100% にするのに 資材 %(materials)s、作業員 %(labor)s 人・ターン（工期 %(turns)s ターン以上）。工事の列に並び、公共事業費で失業者を雇って順に工事します。海のマスと整備度 100% のマスは並びません。",
          "1マスを 0% から 100% にするのに 資材 %(materials)s、作業員 %(labor)s 人・ターン（工期 %(turns)s ターン以上）。工事の列に並び、公共事業費で失業者を雇って順に工事します。海のマスと整備度 100% のマスは並びません。",
          d.turns,
        ),
        { materials: materials || gettext("なし"), labor: d.labor.toLocaleString(), turns: d.turns },
        true,
      )
      : "";
    return `
      <label>${escapeHtml(gettext("種類"))} <select data-infra-kind>${options}</select></label>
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

  /** 確かめる命令の中身: 空いたマスの建設の欄か、建て増しの欄（今できる時だけ）。 */
  buildPayload() {
    const form = this.el.querySelector("[data-form=build], [data-form=expand][data-check]");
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
   * 今の島で建てられる（建て増せる）かをサーバーに聞き、建てられないなら理由を出す（それでも命令は
   * 足せる）。通勤圏の労働者の数も出し、住民がいなければ工事が進まないことを知らせる。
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
        ? interpolate(
          ngettext("通勤圏（%(radius)s マス以内）の労働者 %(labor)s 人（うち就業者 %(employed)s 人）",
            "通勤圏（%(radius)s マス以内）の労働者 %(labor)s 人（うち就業者 %(employed)s 人）", commute.radius),
          { radius: commute.radius, labor: commute.labor.toLocaleString(), employed: commute.employed.toLocaleString() },
          true,
        )
        : "";
      // 病院（UI-145）: ここに建てると新しく医療の届く人の見込みと、届く人の多いマス
      const care = commute ? res.data.health : null;
      if (care) commuteSlot.append(document.createElement("br"), care.text);
    }
    if (res.ok && !res.data.ok) slot.textContent = interpolate(gettext("現状では建設できません: %(reason)s"), { reason: res.data.text }, true);
    else if (commute && commute.labor === 0) slot.textContent = gettext("通勤圏に住民がいないため、労働者を雇えず工事も操業も進みません。");
    else {
      // 建てられても、送電網や働き手で止まりそうなら知らせる（確かめの notes）。原料の注意は新しく
      // 建てる時だけ（建て増しは、もう動いている施設の作り方のまま）
      const notes = (res.ok && res.data.notes) || [];
      const inputs = this.info.facility ? "" : this.inputWarning(payload);
      slot.textContent = [...notes, inputs].filter(Boolean).join("\n");
    }
  }
}

function idSet(text) {
  return new Set((text || "").split(",").filter(Boolean));
}

function people(count) {
  return interpolate(ngettext("%(count)s 人", "%(count)s 人", count), { count: count.toLocaleString() }, true);
}

function staffing(workers, needed) {
  return interpolate(ngettext("%(workers)s / %(count)s 人", "%(workers)s / %(count)s 人", needed),
    { workers: workers.toLocaleString(), count: needed.toLocaleString() }, true);
}

function table(rows) {
  const body = rows.map(([k, v]) => `<tr><th>${escapeHtml(k)}</th><td>${escapeHtml(v)}</td></tr>`).join("");
  return `<div class="table-scroll"><table class="info wrap-heads">${body}</table></div>`;
}

/** 銀行の帳簿（直近の統計）と預金金利・破綻。 */
function bankHtml(b) {
  const rows = [];
  if (b.failed != null) {
    const message = b.failed_reason === "liquidity"
      ? gettext("%(date)sに資金繰りに行き詰まり破綻しました（新しい融資と預金の受け入れを止めています）")
      : gettext("%(date)sに債務超過で破綻しました（新しい融資と預金の受け入れを止めています）");
    rows.push([gettext("破綻"), interpolate(message, { date: turnDate(b.failed) }, true)]);
  }
  if (b.crunch_until != null) {
    rows.push([gettext("融資の停止"), interpolate(
      gettext("国債の債務不履行で損をしたため、%(date)sまで新しい融資を止めています（返す元金の借り換えだけ）"),
      { date: turnDate(b.crunch_until) },
      true,
    )]);
  }
  if (b.deposits != null) rows.push([gettext("預金"), b.deposits]);
  if (b.loans != null) rows.push([gettext("融資"), b.loans]);
  if (b.net_worth != null) rows.push([gettext("自己資本"), b.net_worth]);
  if (b.capital_ratio != null) {
    rows.push([gettext("自己資本比率"), b.capital_ratio
      ? interpolate(gettext("%(ratio)s（規制 %(min)s 以上）"), { ratio: b.capital_ratio, min: b.regulatory_ratio }, true)
      : interpolate(gettext("融資なし（規制 %(min)s 以上）"), { min: b.regulatory_ratio }, true)]);
  }
  rows.push([gettext("預金金利（年）"), b.deposit_rate]);
  if (b.emergency) rows.push([gettext("緊急の貸し出しの上限"), b.emergency]);
  const turn = b.turn != null ? ` <small class="heading-date">${escapeHtml(turnDate(b.turn))}</small>` : "";
  return `<h4>${escapeHtml(gettext("銀行の帳簿"))}${turn}</h4>${table(rows)}`;
}

/** 施設の借入（融資ごと）。 */
function loansHtml(loans) {
  const rows = loans.map((l) => {
    const label = interpolate(gettext("%(lender)s・%(purpose)s"), { lender: l.lender, purpose: l.purpose }, true);
    return [label, l.arrears
      ? interpolate(ngettext("%(balance)s（年利 %(rate)s・返済の遅れ %(count)s 回）", "%(balance)s（年利 %(rate)s・返済の遅れ %(count)s 回）", l.arrears),
        { balance: l.balance, rate: l.rate, count: l.arrears }, true)
      : interpolate(gettext("%(balance)s（年利 %(rate)s）"), { balance: l.balance, rate: l.rate }, true)];
  });
  return `<h4>${escapeHtml(gettext("借入"))}</h4>${table(rows)}`;
}

/** 工期の書き方。ターン数は、資材と人手がそろったときの長さ（足りない間は工事が進まないので、輸入を待つと
 * ずっと長くなる。掲示板 t/25 #194）。 */
function buildTime(turns) {
  return interpolate(ngettext("工期 %(turns)s ターン（資材と人手がそろった場合）", "工期 %(turns)s ターン（資材と人手がそろった場合）", turns), { turns }, true);
}

/** 工期と作業員はそれぞれの数で単複を選ぶ。 */
function workCost(turns, labor, goods) {
  const time = interpolate(ngettext("工期 %(turns)s ターン", "工期 %(turns)s ターン", turns), { turns }, true);
  const workers = interpolate(ngettext("作業員 %(count)s 人", "作業員 %(count)s 人", labor), { count: labor.toLocaleString() }, true);
  return interpolate(gettext("%(time)s ／ %(workers)s ／ %(goods)s"), { time, workers, goods }, true);
}

function goodsText(list) {
  return list.map((g) => `${g.name} ${formatQuantity(g.amount)}${g.unit ? ` ${g.unit}` : ""}`).join(gettext("、"));
}
