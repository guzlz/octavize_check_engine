/** @odoo-module **/
/**
 * v3.23-j : Widget OWL pour la vue opérateur des sessions engine.control.*.
 * Render les sections/sous-tableaux/lignes en cards nested (même pattern
 * visuel que template_structure mais READ-ONLY sur la structure et
 * EDITABLE sur les measures + verdict).
 *
 * Pour les sous-tableaux multi-positions (positions_count_fixed > 1) :
 * 1 colonne de saisie par position. Pour positions_mode='single' : 1 colonne.
 */
import { Component, useState, onWillStart, onWillUpdateProps } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { _t } from "@web/core/l10n/translation";


const VERDICT_OPTIONS = [
    ["none", "—"],
    ["keep", "Garder"],
    ["repair", "Réparer"],
    ["replace", "Remplacer"],
];


export class EngineControlSessionStructure extends Component {
    static template = "octavize_check_engine.EngineControlSessionStructure";
    static props = {
        "*": true,
    };

    setup() {
        this.orm = useService("orm");
        this.notification = useService("notification");
        // v19.0.36.102.0 — service action : ouvre la POPUP CQ vilebrequin
        // « 1ère partie » que action_validate retourne (act_window target=new).
        this.action = useService("action");
        this.state = useState({
            sections: [],     // [{id, name, subsections: [{...subsection, lines: [{...line, measures: [...]}]}]}]
            catchall: [],     // lignes sans subsection_id (legacy, kept for filter)
            catchallGroups: [], // v29.0.9 : catchall groupé par section
            catchallSearch: "",
            // v19.0.29.0.27 : collapse + search par catchall (UX opérateur).
            // catchallCollapsed[sectionId] : true=collapsed (default), false=expanded.
            // Clé "_global_" pour le catchall legacy non-rattaché à une section.
            catchallCollapsed: {},
            catchallSearchBySection: {},  // {sectionId: "search query"}
            bomQtyByProduct: {},  // v3.23-q38
            sessionInfo: null,
            loading: true,
            saving: false,
            // v19.0.31.0.19 (2026-05-22) — UX validation : IDs des lignes
            // requises non saisies après un clic "Valider le contrôle".
            // Reset au clic suivant (ou après saisie réussie). Set pour
            // lookup O(1) côté template (state.highlightedLineIds.has(id)).
            highlightedLineIds: new Set(),
        });
        this.VERDICT_OPTIONS = VERDICT_OPTIONS;

        // v19.0.31.0.19 (2026-05-22) — Expose une API publique au parent
        // (ex: EngineControlSessionDialog shopfloor) qui doit déclencher
        // validateSession() ET récupérer le résultat highlight rouge. Si
        // le parent passe `exposeApi: (api) => {...}`, on lui transmet
        // une référence permettant `api.validateSession()`.
        if (typeof this.props.exposeApi === "function") {
            this.props.exposeApi({
                validateSession: () => this.validateSession(),
            });
        }

        onWillStart(async () => {
            await this.reload();
        });
        onWillUpdateProps(async (nextProps) => {
            // v3.25-bb : utilise la même résolution que sessionId getter
            // pour détecter le changement (resId direct OU M2o field).
            const r = nextProps?.record;
            let newId = null;
            if (r) {
                if (r.resModel === "engine.control.session") {
                    newId = r.resId || null;
                } else {
                    const path = nextProps?.session_id_path;
                    if (path && r.data) {
                        const val = r.data[path];
                        if (Array.isArray(val) && val[0]) newId = val[0];
                        else if (typeof val === "number") newId = val;
                        else if (val && typeof val === "object" && "id" in val) newId = val.id;
                    }
                }
            }
            if (newId !== this._currentSessionId) {
                this._currentSessionId = newId;
                await this.reload();
            }
        });
    }

    get sessionId() {
        // v3.25-bb : si le widget est monté sur un autre modèle que
        // engine.control.session (ex: mrp.production.form), un prop
        // `session_id_path` peut pointer vers le M2o session à utiliser.
        // Exemple XML : <widget name="..." session_id_path="engine_control_session_valorisation_id"/>
        const r = this.props?.record;
        if (!r) return null;
        if (r.resModel === "engine.control.session") {
            return r.resId || null;
        }
        const path = this.props?.session_id_path;
        if (path && r.data) {
            const val = r.data[path];
            if (Array.isArray(val) && val[0]) return val[0];
            if (typeof val === "number") return val;
            if (val && typeof val === "object" && "id" in val) return val.id;
        }
        return null;
    }

    get isReadonly() {
        // v19.0.36.95.0 (Augustin 2026-05-31) — lit l'état de la SESSION, pas
        // du record parent. Quand le widget est embarqué dans l'OF via
        // session_id_path, this.props.record est la MO (mrp.production), dont
        // le state n'est JAMAIS validated/cancelled → une session validée
        // s'affichait éditable (bouton Valider visible). On lit le vrai state
        // de la session, chargé dans sessionInfo. Fallback sur le record
        // (cas où le widget est ouvert directement sur engine.control.session).
        const state = (this.state.sessionInfo && this.state.sessionInfo.state)
            || this.props?.record?.data?.state;
        return ["validated", "cancelled"].includes(state);
    }

    // v3.24-p (2026-05-15) : drive l'UI session selon le toggle
    // control_type.verdict_on_lines. Si false (rectif/CQ/garantie) :
    // pas de colonne VERDICT PRODUIT, pas de pills keep/repair/replace.
    get verdictOnLines() {
        return !!(this.state.sessionInfo && this.state.sessionInfo.verdict_on_lines);
    }

    // v19.0.36.93.0 — CQ vilebrequin « 1ère partie » (phase valo) : validation
    // interdite ici (se fait au poste rectif). On masque le bouton « Valider »
    // → l'opérateur ne fait que saisir (auto-save). cf §17 revue_process.
    get validationLocked() {
        return !!(
            this.state.sessionInfo
            && this.state.sessionInfo.engine_validation_locked
        );
    }

    async reload() {
        const sid = this.sessionId;
        if (!sid) {
            this.state.loading = false;
            return;
        }
        // v3.23-p : éviter flicker — loading=true seulement au premier load
        // (avant que state.sections soit peuplé). Aux reload suivants (après
        // saisie), on garde l'ancien contenu affiché pendant que les requêtes
        // tournent. state.saving indique l'activité réseau ailleurs.
        if (this.state.sections.length === 0 && this.state.catchall.length === 0) {
            this.state.loading = true;
        }
        try {
            // v3.23-q43+q44 : sync les measures avec le template courant
            // (idempotent : crée les measures manquantes si l'admin a
            // modifié "Contrôle par pièce" / positions après création
            // de la session). Idempotent, peut être appelé à chaque reload.
            // Notif si N measures créées (feedback user).
            try {
                const result = await this.orm.call(
                    "engine.control.session", "sync_measures_with_template",
                    [[sid]],
                );
                if (result && result.nb_created > 0) {
                    this.notification.add(
                        _t("Session synchronisée : %s saisies créées.").replace(
                            "%s", result.nb_created,
                        ),
                        { type: "success" },
                    );
                }
            } catch (e) {
                console.warn("sync_measures_with_template failed", e);
            }
            const [sessionInfo] = await this.orm.read(
                "engine.control.session",
                [sid],
                [
                    "state", "template_id", "is_preview",
                    "control_type_code", "bom_id",
                    // v3.24-p (2026-05-15) : drive l'UI session (drop colonne
                    // VERDICT PRODUIT + pills keep/repair/replace) si type
                    // de contrôle sans verdict (rectif, CQ, garantie).
                    "control_type_id",
                    // v19.0.36.93.0 : masque le bouton Valider sur le CQ
                    // vilebrequin « 1ère partie » (validation au poste rectif).
                    "engine_validation_locked",
                ],
            );
            // v3.24-p : recharger verdict_on_lines depuis engine.control.type
            // (pas exposé en related sur la session, on le lit en 1 read).
            let verdictOnLines = true;
            if (sessionInfo.control_type_id) {
                const [ct] = await this.orm.read(
                    "engine.control.type",
                    [sessionInfo.control_type_id[0]],
                    ["verdict_on_lines"],
                );
                verdictOnLines = !!(ct && ct.verdict_on_lines);
            }
            sessionInfo.verdict_on_lines = verdictOnLines;
            // v3.23-q38 + v29.0.18 : map qty BOM (cascade phantom-aware
            // via bom.explode() côté serveur). Sans explode, après la
            // refonte phantom v28.0.24, on ne voyait que les sub-BOMs
            // racine (5 entrées) et pas les pièces feuilles (Soupape ADM
            // ×6, Vis culasse ×12, etc.). Retourne {by_product, by_bom_line}.
            // Le widget privilégie by_bom_line[pg.bom_line_id] pour
            // distinguer 2 PGs partageant le même product (ex Soupape ADM
            // B1 vs B2). Fallback by_product si pas de bom_line_id.
            let bomQtyByProduct = {};
            let bomQtyByBomLine = {};
            try {
                const qtyResp = await this.orm.call(
                    "engine.control.session",
                    "get_bom_qty_by_product",
                    [sid],
                );
                bomQtyByProduct = qtyResp.by_product || {};
                bomQtyByBomLine = qtyResp.by_bom_line || {};
            } catch (_e) {
                bomQtyByProduct = {};
                bomQtyByBomLine = {};
            }
            // v29.0.10 : on charge TOUTES les lignes (incluant les headers
            // display_type=line_section qui sont catch-all et marquent les
            // groupes par section). Les autres display_type (line_subsection)
            // restent filtrés ailleurs (PG headers gérés via subsections).
            const lines = await this.orm.searchRead(
                "engine.control.line",
                [["session_id", "=", sid]],
                [
                    "id", "name", "sequence", "section_id", "subsection_id",
                    "display_type",
                    "input_type", "required",
                    "verdict", "line_verdict_auto", "is_manual_override",
                    "manual_verdict_reason", "is_complete",
                    "is_catchall", "catchall_section_id",  // v29.0.11
                    "template_line_id", "product_id", "bom_line_id",  // v29.0.19 : bom_line_id pour badge qty catchall
                    "piece_index",  // v3.23-q45
                ],
                { order: "sequence, id" },
            );
            // Measures
            const lineIds = lines.map((l) => l.id);
            const measures = lineIds.length ? await this.orm.searchRead(
                "engine.control.measure",
                [["line_id", "in", lineIds]],
                [
                    "id", "line_id", "position", "position_label",
                    "value_measure", "value_option_id", "value_boolean",
                    "is_set", "value_text", "note", "measure_verdict",
                    "photo_count", "photo_ids",  // v3.24-a/c : badge + thumbnails
                    "snapshot_tolerance_keep_min", "snapshot_tolerance_keep_max",
                    "snapshot_tolerance_repair_min", "snapshot_tolerance_repair_max",
                    "snapshot_tolerance_unit", "snapshot_tolerance_nominal",
                ],
                { order: "line_id, position, id" },
            ) : [];
            // Options pour input_type=selection (par template_line)
            const tlIds = [...new Set(
                lines.filter((l) => l.template_line_id).map((l) => l.template_line_id[0])
            )];
            const options = tlIds.length ? await this.orm.searchRead(
                "engine.control.template.option",
                [["line_id", "in", tlIds]],
                ["id", "line_id", "name", "verdict_mapping"],
                { order: "line_id, sequence, id" },
            ) : [];
            const optionsByLine = {};
            for (const opt of options) {
                const tlId = opt.line_id[0];
                if (!optionsByLine[tlId]) optionsByLine[tlId] = [];
                optionsByLine[tlId].push(opt);
            }
            // Subsections (pour metadata input_type, positions_mode, position_label)
            const subIds = [...new Set(
                lines.filter((l) => l.subsection_id).map((l) => l.subsection_id[0])
            )];
            const subsections = subIds.length ? await this.orm.searchRead(
                "engine.control.template.subsection",
                [["id", "in", subIds]],
                [
                    "id", "name", "sequence", "section_id", "product_group_id",
                    "input_type", "positions_mode", "positions_count_fixed",
                    "position_label_template",
                ],
                { order: "sequence, id" },
            ) : [];
            // Product groups (v3.23-p, niv 3 — porte produit + verdict consolidé)
            const pgIds = [...new Set(
                subsections.filter((s) => s.product_group_id)
                    .map((s) => s.product_group_id[0])
            )];
            const productGroups = pgIds.length ? await this.orm.searchRead(
                "engine.control.template.product_group",
                [["id", "in", pgIds]],
                ["id", "name", "sequence", "section_id", "product_id",
                 "bom_line_id",  // v29.0.18 : pour badge qty par bom_line spécifique
                 "rectif_control_type_id", "is_catchall",
                 "positions_are_separate_parts"],  // v3.23-q37 / v3.24-n
                 // v19.0.31.0.58 : compact_pieces_on_single_row DROPÉ.
                { order: "sequence, id" },
            ) : [];
            // Sections (load ALL sections du template pour reconstruire l'arbre)
            const sections = sessionInfo.template_id ? await this.orm.searchRead(
                "engine.control.template.section",
                [["template_id", "=", sessionInfo.template_id[0]]],
                ["id", "name", "sequence", "parent_id"],
                { order: "sequence, id" },
            ) : [];
            // Build measures by line_id
            const measuresByLine = {};
            for (const m of measures) {
                const lid = m.line_id[0];
                if (!measuresByLine[lid]) measuresByLine[lid] = [];
                measuresByLine[lid].push(m);
            }
            // Build line indexing
            // v29.0.10 : on inclut les headers display_type=line_section dans
            // catchallLines UNIQUEMENT si is_catchall=true (= séparateur
            // visuel de groupe catchall par section). Les headers
            // display_type non-catchall sont des séparateurs des sections
            // normales — on les ignore (le rendu se fait via state.sections).
            const linesBySub = {};
            const catchallLines = [];
            for (const line of lines) {
                line.measures = measuresByLine[line.id] || [];
                line.options = line.template_line_id
                    ? optionsByLine[line.template_line_id[0]] || []
                    : [];
                if (line.display_type && !line.is_catchall) {
                    // Header section/subsection normal → géré via state.sections
                    continue;
                }
                if (line.is_catchall) {
                    // Ligne (ou header) catchall → groupe à part
                    catchallLines.push(line);
                    continue;
                }
                if (!line.subsection_id) {
                    // ligne sans subsection_id non-catchall (legacy) → catchall
                    catchallLines.push(line);
                    continue;
                }
                const sid = line.subsection_id[0];
                if (!linesBySub[sid]) linesBySub[sid] = [];
                linesBySub[sid].push(line);
            }
            // Position labels per subsection + attach lines
            for (const sub of subsections) {
                sub.lines = linesBySub[sub.id] || [];
                const count = sub.positions_mode === "fixed"
                    ? (sub.positions_count_fixed || 1)
                    : 1;
                sub.position_count = count;
                const tplStr = sub.position_label_template || "Pos {n}";
                sub.position_labels = [];
                for (let i = 1; i <= count; i++) {
                    try {
                        sub.position_labels.push(tplStr.replace("{n}", i));
                    } catch (e) {
                        sub.position_labels.push(`Pos ${i}`);
                    }
                }
                // v19.0.38.185.0 : le nb de positions est désormais PAR LIGNE
                // (override template). On le dérive des measures réellement
                // matérialisées sur la session line (source de vérité), pas du
                // sous-tableau — sinon une ligne à N points dans un sous-tableau
                // à 1 point n'afficherait qu'1 saisie (les autres masquées).
                for (const line of sub.lines) {
                    const positions = (line.measures || [])
                        .map((m) => m.position)
                        .filter((p) => p);
                    const n = positions.length ? Math.max(...positions) : 1;
                    line.position_count = Math.max(1, n);
                    line.position_labels = [];
                    for (let i = 1; i <= line.position_count; i++) {
                        const m = (line.measures || []).find(
                            (mm) => mm.position === i,
                        );
                        line.position_labels.push(
                            (m && m.position_label) || tplStr.replace("{n}", i),
                        );
                    }
                }
            }
            // v3.23-p : 4 niveaux — attach subsections aux product_groups + compute
            // verdict consolidé par produit (pire-cas keep<repair<replace).
            const subsByPG = {};
            for (const sub of subsections) {
                if (!sub.product_group_id) continue;
                const pgId = sub.product_group_id[0];
                if (!subsByPG[pgId]) subsByPG[pgId] = [];
                subsByPG[pgId].push(sub);
            }
            const verdictPriority = { none: 0, keep: 1, repair: 2, replace: 3 };
            const worstVerdict = (verdicts) => {
                let best = "none", bestP = 0;
                for (const v of verdicts) {
                    const p = verdictPriority[v] || 0;
                    if (p > bestP) { bestP = p; best = v; }
                }
                return best;
            };
            for (const pg of productGroups) {
                pg.subsections = subsByPG[pg.id] || [];
                // Collect all verdicts from all lines in all subsections
                const allLineVerdicts = [];
                for (const sub of pg.subsections) {
                    for (const line of sub.lines) {
                        allLineVerdicts.push(line.verdict || "none");
                    }
                }
                pg.consolidated_verdict = worstVerdict(allLineVerdicts);
                pg.total_lines = allLineVerdicts.length;
                pg.lines_done = allLineVerdicts.filter(
                    (v) => v && v !== "none"
                ).length;
                // v3.23-q37 : verdict par position pour PG "pièces séparées".
                // pour chaque position p, prend le pire-cas des measure_verdict
                // à cette position sur toutes les lignes des sous-sections du PG.
                pg.position_verdicts = [];
                pg.position_count = 0;
                if (pg.positions_are_separate_parts) {
                    // Trouve le N max parmi les subsections multi-pos du PG
                    let nMax = 1;
                    for (const sub of pg.subsections) {
                        if ((sub.position_count || 1) > nMax) {
                            nMax = sub.position_count || 1;
                        }
                    }
                    pg.position_count = nMax;
                    for (let p = 1; p <= nMax; p++) {
                        const posVerdicts = [];
                        for (const sub of pg.subsections) {
                            for (const line of sub.lines) {
                                for (const m of (line.measures || [])) {
                                    if (m.position === p && m.measure_verdict) {
                                        posVerdicts.push(m.measure_verdict);
                                    }
                                }
                            }
                        }
                        pg.position_verdicts.push(worstVerdict(posVerdicts));
                    }
                }
            }
            // Attach product_groups to sections
            const pgsBySection = {};
            for (const pg of productGroups) {
                if (!pg.section_id) continue;
                const secId = pg.section_id[0];
                if (!pgsBySection[secId]) pgsBySection[secId] = [];
                pgsBySection[secId].push(pg);
            }
            for (const section of sections) {
                section.product_groups = pgsBySection[section.id] || [];
            }
            // Build section children tree
            const byId = {};
            for (const sec of sections) {
                byId[sec.id] = sec;
                sec.children = [];
            }
            for (const sec of sections) {
                if (sec.parent_id && byId[sec.parent_id[0]]) {
                    byId[sec.parent_id[0]].children.push(sec);
                }
            }
            // v3.23-q35 : ne plus filtrer les sections vides — l'opérateur
            // doit voir TOUTES les sections du template, même celles sans
            // contrôle (visibilité du périmètre, repère visuel).
            for (const sec of sections) {
                sec.children = sec.children.sort(
                    (a, b) => (a.sequence - b.sequence) || (a.id - b.id)
                );
            }
            const rootSections = sections
                .filter((s) => !s.parent_id)
                .sort((a, b) => (a.sequence - b.sequence) || (a.id - b.id));
            // v29.0.13 : calcul du niveau hiérarchique (1=root, 2+=enfants)
            // pour styliser différemment les bandeaux (template XML utilise
            // renderSection.level).
            const assignLevel = (sec, lvl) => {
                sec.level = lvl;
                for (const child of (sec.children || [])) {
                    assignLevel(child, lvl + 1);
                }
            };
            for (const root of rootSections) {
                assignLevel(root, 1);
            }
            // v29.0.11 : indexer les lignes catchall PAR section (via
            // catchall_section_id). Chaque section a son propre catchall
            // imbriqué dans son rendu (au lieu d'un méga catchall en bas).
            const catchallLinesBySec = {};
            const catchallOrphan = [];
            for (const line of catchallLines) {
                if (line.display_type === "line_section") continue; // header
                if (line.display_type) continue;
                const secId = line.catchall_section_id
                    ? line.catchall_section_id[0]
                    : null;
                if (secId) {
                    if (!catchallLinesBySec[secId]) catchallLinesBySec[secId] = [];
                    catchallLinesBySec[secId].push(line);
                } else {
                    catchallOrphan.push(line);
                }
            }
            // Attache catchallLines à chaque section (récursif)
            const attachCatchallToSec = (sec) => {
                sec.catchallLines = (catchallLinesBySec[sec.id] || []).sort(
                    (a, b) => (a.sequence - b.sequence) || (a.id - b.id)
                );
                for (const child of (sec.children || [])) {
                    attachCatchallToSec(child);
                }
            };
            for (const sec of sections) attachCatchallToSec(sec);
            this.state.sections = rootSections;
            this.state.catchall = catchallOrphan;
            this.state.sessionInfo = sessionInfo;
            this.state.bomQtyByProduct = bomQtyByProduct;  // v3.23-q38
            this.state.bomQtyByBomLine = bomQtyByBomLine;  // v29.0.18
        } catch (err) {
            this.notification.add(
                _t("Erreur de chargement: ") + (err.message || err),
                { type: "danger" },
            );
        } finally {
            this.state.loading = false;
        }
    }

    async _withSaving(fn) {
        this.state.saving = true;
        try {
            return await fn();
        } catch (err) {
            this.notification.add(
                _t("Erreur: ") + (err.message || err),
                { type: "danger" },
            );
        } finally {
            this.state.saving = false;
        }
    }

    // v19.0.31.0.57 — Q3 saisie facile : debounced soft-reload pour les
    // saisies textuelles/numériques. Le full reload() rebuild le DOM et fait
    // perdre le focus + la valeur de l'input en cours quand le mécanicien
    // tape vite. Solution : différer le reload de `delay` ms, et le re-décaler
    // si un input est encore focused au moment où le timer expire. Ainsi le
    // DOM n'est jamais reconstruit pendant que l'opérateur tape.
    _scheduleReload(delay = 1500) {
        if (this._reloadTimer) {
            clearTimeout(this._reloadTimer);
        }
        this._reloadTimer = setTimeout(async () => {
            const root = this.__owl__?.bdom?.parentEl || document;
            const active = document.activeElement;
            if (
                active && active !== document.body
                && active.tagName === "INPUT"
                && (root.contains?.(active) ?? true)
            ) {
                this._reloadTimer = null;
                this._scheduleReload(1000);
                return;
            }
            this._reloadTimer = null;
            try {
                await Promise.all([
                    this.reload(),
                    this.props.record?.load(),
                ]);
            } catch (err) {
                // Ne pas crasher si le record est entre-temps invalide.
            }
        }, delay);
    }

    // v19.0.31.0.59 — Reload immédiat pour les "cases à cocher" (pills,
    // booléens, options, photos). Sans feedback immédiat, l'opérateur croit
    // que son clic n'a pas été pris en compte. Cancel tout scheduled reload
    // en attente pour éviter un double reload.
    async _immediateReload() {
        if (this._reloadTimer) {
            clearTimeout(this._reloadTimer);
            this._reloadTimer = null;
        }
        try {
            await Promise.all([
                this.reload(),
                this.props.record?.load(),
            ]);
        } catch (err) {
            // Ne pas crasher si le record est entre-temps invalide.
        }
    }

    // v19.0.31.0.59 — Helper unifié : applique le bon mode de reload selon
    // le paramètre `immediate` (true pour cases à cocher, false par défaut
    // pour saisie textuelle/numérique).
    async _syncAfterWrite({ immediate = false } = {}) {
        if (immediate) {
            await this._immediateReload();
        } else {
            this._scheduleReload();
        }
    }

    // ─── Saisies measure ──────────────────────────────────────────────
    // v28.0.23 (2026-05-17) — REVERT à l'ancien système : reload() après
    // chaque write pour rafraîchir le verdict consolidé / les compteurs.
    // L'optimistic patch local ne propageait pas la mise à jour visuelle.
    // L'enregistrement (orm.write) se fait à chaque clic — pas besoin de
    // bouton "Enregistrer" explicite.
    async updateMeasure(measureId, field, value, opts = {}) {
        // v19.0.31.0.57 + v19.0.31.0.59 : patch optimiste local + reload
        // unifié via _syncAfterWrite (immédiat ou debounced selon opts).
        this._patchLocalMeasure(measureId, field, value);
        await this._withSaving(async () => {
            await this.orm.write(
                "engine.control.measure", [measureId], { [field]: value },
            );
            await this._syncAfterWrite({ immediate: !!opts.immediate });
        });
    }

    // v19.0.31.0.57 — Patch optimiste : pose immédiatement la nouvelle
    // valeur dans le state local pour que l'UI reflète la saisie sans
    // attendre l'aller-retour serveur + reload. Le scheduled reload
    // resynchronise ensuite les verdicts consolidés / line.verdict.
    _patchLocalMeasure(measureId, field, value) {
        for (const section of (this.state.sections || [])) {
            for (const sub of (section.subsections || [])) {
                for (const line of (sub.lines || [])) {
                    for (const m of (line.measures || [])) {
                        if (m.id === measureId) {
                            m[field] = value;
                            m.is_set = true;
                            return;
                        }
                    }
                }
            }
            // catchall product groups : structure similaire
            for (const pg of (section.product_groups || [])) {
                for (const sub of (pg.subsections || [])) {
                    for (const line of (sub.lines || [])) {
                        for (const m of (line.measures || [])) {
                            if (m.id === measureId) {
                                m[field] = value;
                                m.is_set = true;
                                return;
                            }
                        }
                    }
                }
            }
        }
    }

    async validateSession() {
        const sid = this.sessionId;
        if (!sid) return;
        await this._withSaving(async () => {
            try {
                // v19.0.31.0.19 (2026-05-22) — Pré-check UX : interroge le
                // backend pour lister les lignes requises non saisies AVANT
                // d'appeler action_validate. Si KO, highlight rouge + scroll
                // vers la première ligne en défaut, et on N'APPELLE PAS
                // action_validate (sinon UserError lever et toast rouge sans
                // indication visuelle sur les lignes).
                const preCheck = await this.orm.call(
                    "engine.control.session",
                    "action_check_required_lines",
                    [[sid]],
                );
                const incompleteIds = (preCheck && preCheck.incomplete_line_ids) || [];
                if (incompleteIds.length > 0) {
                    this.state.highlightedLineIds = new Set(incompleteIds);
                    // v19.0.31.0.60 — Cycle : à chaque clic sur Valider, on
                    // avance vers la PROCHAINE ligne incomplète si la liste
                    // est inchangée depuis la dernière tentative. Si la liste
                    // a changé (l'opérateur a complété/ajouté entre temps),
                    // on repart à 0.
                    const prevIds = this._highlightLastIds || [];
                    const sameList = (
                        prevIds.length === incompleteIds.length
                        && prevIds.every((id, i) => id === incompleteIds[i])
                    );
                    if (sameList) {
                        this._highlightCursor = (
                            (this._highlightCursor || 0) + 1
                        ) % incompleteIds.length;
                    } else {
                        this._highlightCursor = 0;
                        this._highlightLastIds = [...incompleteIds];
                    }
                    this.notification.add(
                        _t(
                            "%s ligne(s) requise(s) non saisie(s). Voir les cases en rouge.",
                        ).replace("%s", incompleteIds.length),
                        { type: "warning", sticky: false },
                    );
                    await this._scrollToCurrentHighlighted();
                    return;
                }
                // Pré-check OK → reset highlight + cycle + validation
                this.state.highlightedLineIds = new Set();
                this._highlightCursor = 0;
                this._highlightLastIds = [];
                const validateResult = await this.orm.call(
                    "engine.control.session", "action_validate", [[sid]],
                );
                // v19.0.36.99.0 (Augustin 2026-05-31) — la validation a réussi
                // côté serveur → VERROUILLE l'UI immédiatement (nouvel objet =
                // re-render OWL garanti, isReadonly passe à true tout de suite).
                // Avant : on dépendait du timing de reload(), relancé en
                // PARALLÈLE par onWillUpdateProps via record.load() (race) →
                // l'affichage restait éditable tant qu'on ne rechargeait pas la
                // page entière. On séquence désormais reload() PUIS record.load()
                // pour éliminer la race.
                if (this.state.sessionInfo) {
                    this.state.sessionInfo = {
                        ...this.state.sessionInfo,
                        state: "validated",
                    };
                }
                await this.reload();
                await this.props.record?.load();
                this.notification.add(
                    _t("Contrôle validé."),
                    { type: "success" },
                );
                // v19.0.36.102.0 — si action_validate retourne une action
                // (popup CQ vilebrequin « 1ère partie »), on l'ouvre.
                if (validateResult
                        && validateResult.type === "ir.actions.act_window") {
                    await this.action.doAction(validateResult);
                }
            } catch (e) {
                this.notification.add(
                    e?.data?.message || e?.message || _t("Validation impossible."),
                    { type: "danger", sticky: true },
                );
            }
        });
    }

    // v19.0.31.0.19 (2026-05-22) — best-effort : scroll vers la première
    // ligne marquée en rouge après un échec de pré-check.
    // v19.0.31.0.60 — curseur cyclique : chaque clic sur Valider avance vers
    // la prochaine ligne incomplète si la liste est inchangée.
    // v19.0.31.0.61 — robustifié : attend 2 frames pour le re-render OWL,
    // remonte tous les conteneurs scrollables (overflow:auto|scroll) pour
    // forcer le scroll quand le widget est imbriqué dans un dialog ou un
    // panel scrollable (shopfloor, form view).
    async _scrollToCurrentHighlighted() {
        const ids = this._highlightLastIds || [];
        if (!ids.length) return;
        const cursor = (this._highlightCursor || 0) % ids.length;
        const targetId = ids[cursor];
        if (!targetId) return;
        // Attend 2 frames pour laisser OWL re-render le t-att-class
        // (Promise.resolve() seul est trop tôt — la patch DOM n'est pas
        // encore appliquée).
        await new Promise((r) => requestAnimationFrame(() => requestAnimationFrame(r)));
        // v19.0.31.0.63 — Fallback data-line-ids : en mode compact (Contrôle
        // par pièce), une row groupe N lignes (1 par pièce physique). L'attribut
        // data-line-ids contient la liste des IDs agrégés, et on cherche avec
        // le sélecteur "~=" qui matche les listes séparées par espaces.
        const el = document.querySelector(
            `[data-line-id="${targetId}"], [data-line-ids~="${targetId}"]`,
        );
        if (!el) {
            // eslint-disable-next-line no-console
            console.warn(
                `[engine.control] _scrollToCurrentHighlighted: élément `
                + `[data-line-id="${targetId}"] introuvable dans le DOM.`,
            );
            return;
        }
        // 1) Scroll natif (fonctionne dans la majorité des cas)
        if (typeof el.scrollIntoView === "function") {
            try {
                el.scrollIntoView({ behavior: "smooth", block: "center", inline: "nearest" });
            } catch (e) {
                el.scrollIntoView(true);
            }
        }
        // 2) Fallback : remonte tous les conteneurs scrollables et ajuste
        // leur scrollTop. Nécessaire quand le widget est dans un Dialog
        // OWL ou un panel avec overflow:auto qui ignore le scrollIntoView
        // smooth (chrome bug ou container avec contain:strict).
        let parent = el.parentElement;
        const elTop = el.getBoundingClientRect().top;
        while (parent && parent !== document.body) {
            const style = window.getComputedStyle(parent);
            const overflowY = style.overflowY;
            if (overflowY === "auto" || overflowY === "scroll") {
                const parentRect = parent.getBoundingClientRect();
                const elRect = el.getBoundingClientRect();
                const desiredOffset = (parentRect.height - elRect.height) / 2;
                const delta = (elRect.top - parentRect.top) - desiredOffset;
                parent.scrollBy({ top: delta, behavior: "smooth" });
            }
            parent = parent.parentElement;
        }
    }

    // v19.0.31.0.19 (2026-05-22) — helper utilisé par le template pour
    // ajouter la classe "o_engine_line_required_missing" sur les tr/td
    // dont line.id est dans state.highlightedLineIds. Centralisé ici pour
    // que les 4 endroits qui rendent une ligne (table métro, table dense
    // par section, catchall par section, catchall global) restent
    // cohérents.
    lineMissingClass(line) {
        if (!line || !this.state.highlightedLineIds || this.state.highlightedLineIds.size === 0) {
            return "";
        }
        return this.state.highlightedLineIds.has(line.id)
            ? " o_engine_line_required_missing"
            : "";
    }

    // v19.0.31.0.63 — En mode compact (Contrôle par pièce), une row groupe
    // N lignes (1 par pièce). Si l'une des pieces a sa line ID dans le set
    // des highlighted, on applique la classe missing sur la row entière.
    compactRowMissingClass(row) {
        if (!row || !row.compactPieces || !row.lineIds || !row.lineIds.length) {
            return "";
        }
        const set = this.state.highlightedLineIds;
        if (!set || set.size === 0) return "";
        for (const id of row.lineIds) {
            if (set.has(id)) return " o_engine_line_required_missing";
        }
        return "";
    }

    // v19.0.31.0.64 — Classe sur la CELLULE de position (P1, P2, ...) en
    // mode compact : encadre uniquement la pièce concernée, pas tous les
    // boutons de la row entière. Évite que toutes les P1..P6 paraissent en
    // erreur quand seule une (ex: P5) est incomplète.
    positionMissingClass(line) {
        if (!line || !this.state.highlightedLineIds || this.state.highlightedLineIds.size === 0) {
            return "";
        }
        return this.state.highlightedLineIds.has(line.id)
            ? " o_engine_position_missing"
            : "";
    }

    onMeasureFloatChange(measure, field, ev) {
        const val = parseFloat(ev.target.value);
        if (Number.isNaN(val)) return;
        if (measure[field] !== val) {
            this.updateMeasure(measure.id, field, val);
        }
    }

    onMeasureTextBlur(measure, ev) {
        const val = ev.target.value;
        if (measure.value_text !== val) {
            this.updateMeasure(measure.id, "value_text", val);
        }
    }

    onMeasureOptionChange(measure, ev) {
        const val = ev.target.value ? parseInt(ev.target.value, 10) : false;
        const current = measure.value_option_id ? measure.value_option_id[0] : false;
        if (current !== val) {
            // v19.0.31.0.59 : reload immédiat (case à cocher).
            this.updateMeasure(measure.id, "value_option_id", val, { immediate: true });
        }
    }

    onMeasureOptionPick(measure, opt) {
        const current = measure.value_option_id ? measure.value_option_id[0] : false;
        // Toggle off si on re-clique sur la valeur déjà sélectionnée
        const newVal = current === opt.id ? false : opt.id;
        // v19.0.31.0.59 : reload immédiat (case à cocher).
        this.updateMeasure(measure.id, "value_option_id", newVal, { immediate: true });
    }

    onMeasureBooleanPick(measure, value) {
        // v28.0.14 : set is_set=True pour distinguer saisi vs non-saisi
        // (sinon Boolean default=False est interprété en NO-GO/replace).
        // v19.0.31.0.59 : reload IMMÉDIAT via _syncAfterWrite(immediate).
        this._patchLocalMeasure(measure.id, "value_boolean", value);
        this._patchLocalMeasure(measure.id, "is_set", true);
        this._withSaving(async () => {
            await this.orm.write(
                "engine.control.measure", [measure.id],
                { value_boolean: value, is_set: true },
            );
            await this._syncAfterWrite({ immediate: true });
        });
    }

    onMeasureBooleanChange(measure, ev) {
        const val = ev.target.checked;
        this._patchLocalMeasure(measure.id, "value_boolean", val);
        this._patchLocalMeasure(measure.id, "is_set", true);
        this._withSaving(async () => {
            await this.orm.write(
                "engine.control.measure", [measure.id],
                { value_boolean: val, is_set: true },
            );
            await this._syncAfterWrite({ immediate: true });
        });
    }

    // v3.24-a (2026-05-15) : MVP photo upload pour input_type='photo'.
    // Ouvre file picker, upload via /web/binary, crée ir.attachment lié
    // au measure (engine.control.measure → photo_ids Many2many).
    openPhotoPicker(measureId) {
        const inp = document.getElementById("photo-input-" + measureId);
        if (inp) inp.click();
    }

    // v19.0.33.0.52 (A8) : picker pour le bloc "photo preuve" (= input
    // accessoire sur toutes les lignes CQ, indépendamment de input_type).
    // Cible le file input avec préfixe `photo-evidence-input-` (distinct
    // du picker principal `photo-input-` qui ne s'affiche que sur
    // input_type='photo').
    openPhotoEvidencePicker(measureId) {
        const inp = document.getElementById("photo-evidence-input-" + measureId);
        if (inp) inp.click();
    }

    async onMeasurePhotoUpload(measure, ev) {
        const files = Array.from(ev.target.files || []);
        if (!files.length) return;
        const newAttachmentIds = [];
        for (const file of files) {
            const dataUrl = await new Promise((resolve, reject) => {
                const reader = new FileReader();
                reader.onload = () => resolve(reader.result);
                reader.onerror = reject;
                reader.readAsDataURL(file);
            });
            // dataUrl = "data:image/png;base64,XXXXX"
            const base64 = dataUrl.split(",")[1];
            const attachId = await this.orm.create("ir.attachment", [{
                name: file.name,
                datas: base64,
                res_model: "engine.control.measure",
                res_id: measure.id,
                mimetype: file.type || "application/octet-stream",
            }]);
            newAttachmentIds.push(attachId[0]);
        }
        // Lier les attachments au measure via Many2many photo_ids
        await this.orm.write("engine.control.measure", [measure.id], {
            photo_ids: newAttachmentIds.map((aid) => [4, aid]),
        });
        ev.target.value = "";  // reset input
        // v19.0.31.0.59 : photo = action ponctuelle → reload immédiat.
        await this._immediateReload();
    }

    // v3.24-c (2026-05-15) : suppression d'une photo. Unlink l'ir.attachment
    // (ON CASCADE retire automatiquement de measure.photo_ids).
    async onMeasurePhotoDelete(measure, attachmentId, ev) {
        ev.stopPropagation();  // évite open zoom
        if (!confirm("Supprimer cette photo ?")) return;
        await this.orm.unlink("ir.attachment", [attachmentId]);
        // v19.0.31.0.59 : photo = action ponctuelle → reload immédiat.
        await this._immediateReload();
    }

    // v3.24-c (2026-05-15) : ouvre la photo plein écran via Odoo image viewer.
    onMeasurePhotoZoom(attachmentId) {
        // Open image in new tab — simple zoom MVP. Pour modal Odoo, faudrait
        // injecter un composant FileViewer.
        window.open(`/web/image/${attachmentId}`, "_blank");
    }

    onLineVerdictPick(line, verdict) {
        const newVal = line.verdict === verdict ? "none" : verdict;
        this.updateLineVerdict(line.id, newVal);
    }

    getVerdictBgClass(verdict) {
        switch (verdict) {
            case "keep": return "success";
            case "repair": return "warning";
            case "replace": return "danger";
            default: return "secondary";
        }
    }

    getVerdictIconClass(verdict) {
        switch (verdict) {
            case "keep": return "fa fa-check";
            case "repair": return "fa fa-wrench";
            case "replace": return "fa fa-times";
            default: return "fa fa-minus";
        }
    }

    getVerdictShortLabel(verdict) {
        switch (verdict) {
            case "keep": return "OK";
            case "repair": return "RÉP";
            case "replace": return "REM";
            default: return "—";
        }
    }

    // ─── Verdict override ─────────────────────────────────────────────
    async updateLineVerdict(lineId, verdict) {
        // v19.0.31.0.59 : reload IMMÉDIAT (clic sur pill = case à cocher).
        // Sans ça, le verdict consolidé du PG ne se met pas à jour visuellement
        // tout de suite et l'opérateur croit que son clic n'a pas pris.
        this._patchLocalLineVerdict(lineId, verdict);
        await this._withSaving(async () => {
            await this.orm.write(
                "engine.control.line", [lineId], { verdict: verdict },
            );
            await this._syncAfterWrite({ immediate: true });
        });
    }

    _patchLocalLineVerdict(lineId, verdict) {
        for (const section of (this.state.sections || [])) {
            for (const sub of (section.subsections || [])) {
                for (const line of (sub.lines || [])) {
                    if (line.id === lineId) {
                        line.verdict = verdict;
                        return;
                    }
                }
            }
            for (const pg of (section.product_groups || [])) {
                for (const sub of (pg.subsections || [])) {
                    for (const line of (sub.lines || [])) {
                        if (line.id === lineId) {
                            line.verdict = verdict;
                            return;
                        }
                    }
                }
            }
        }
    }

    onLineVerdictChange(line, ev) {
        const val = ev.target.value;
        if (line.verdict !== val) {
            this.updateLineVerdict(line.id, val);
        }
    }

    // ─── Helpers UI ───────────────────────────────────────────────────
    getMeasureForPosition(line, position) {
        return line.measures.find((m) => m.position === position) || null;
    }

    /**
     * v3.24-l-decies (2026-05-15) : style inline pour la grille multipos
     * RESPONSIVE auto-fit. Si la largeur dispo permet de mettre toutes les
     * cellules sur 1 ligne, le navigateur le fait. Sinon, wrap automatique.
     *
     * Largeur min de cellule selon input_type :
     *  - measure (input number 60px) → 90px (input 60 + gap 2 + unité "mm" ~22 + marge 6)
     *    v3.24-v (2026-05-15) : passé de 70px à 90px pour garantir que
     *    l'unité (mm/μm) reste à droite de l'input sans wrap sur tablette.
     *  - selection / boolean (3 pills) → 105px
     *  - autres → 90px
     *
     * Sur grand écran (col SAISIE 700px+), 6 cells measure tiennent (6×90
     * + 5×8 gaps = 580px). Sur tablette portrait (~400px col SAISIE), wrap
     * en 2 lignes équilibrées via auto-fit.
     *
     * Row gap 14px (vs col gap 8px) pour aérer visuellement quand wrap
     * en 2 lignes et faire moins mal aux yeux.
     */
    getMultiposGridStyle(count, inputType) {
        let cellMin = 90;
        if (inputType === "measure") cellMin = 90;
        else if (inputType === "selection" || inputType === "boolean") cellMin = 105;
        return `display: grid; grid-template-columns: repeat(auto-fit, minmax(${cellMin}px, max-content)); justify-content: center; gap: 14px 8px;`;
    }

    // v3.23-q38 + v29.0.18 : qty BOM d'un PG. Priorité au bom_line_id
    // spécifique du PG (cas phantom : 2 PGs distincts pour Soupape ADM
    // B1 vs B2 partagent product_id mais ont bom_line_ids différents).
    // Fallback sur product_id si pas de bom_line_id (legacy/catchall).
    getBomQtyForPG(pg) {
        const blId = pg.bom_line_id ? pg.bom_line_id[0] : null;
        if (blId) {
            const qtyBl = (this.state.bomQtyByBomLine || {})[blId];
            if (qtyBl) return Math.max(1, Math.round(qtyBl));
        }
        const pid = pg.product_id ? pg.product_id[0] : null;
        if (!pid) return 1;
        const qty = (this.state.bomQtyByProduct || {})[pid];
        return Math.max(1, Math.round(qty || 1));
    }

    // v3.23-q41 : qty effective pour comptage positions (per-position rendering).
    // Fallback sur sub.position_count si le BOM lookup échoue.
    getEffectiveQtyForPG(pg) {
        const bomQty = this.getBomQtyForPG(pg);
        let subMax = 1;
        for (const sub of (pg.subsections || [])) {
            if ((sub.position_count || 1) > subMax) {
                subMax = sub.position_count || 1;
            }
        }
        return Math.max(bomQty, subMax);
    }

    // v3.23-q42 / v3.23-q45 : qty pour le badge × N affiché à côté du nom
    // produit. Refonte q45 — toujours bomQty (= taille du lot ou nb pièces).
    // Les "positions" sont des mesures internes par pièce, pas des pièces,
    // donc plus de fallback effective.
    getBadgeQtyForPG(pg) {
        return this.getBomQtyForPG(pg);
    }

    // v29.0.19 : badge qty pour une LIGNE catchall (sans PG).
    // bom_line_id en priorité (qty spécifique à la sub-BOM, ex Rondelle
    // soupape ADM sous BOM-CULASSE-B1 = 6), fallback product_id.
    getBadgeQtyForLine(line) {
        const blId = line.bom_line_id ? line.bom_line_id[0] : null;
        if (blId) {
            const qtyBl = (this.state.bomQtyByBomLine || {})[blId];
            if (qtyBl) return Math.max(1, Math.round(qtyBl));
        }
        const pid = line.product_id ? line.product_id[0] : null;
        if (!pid) return 1;
        const qty = (this.state.bomQtyByProduct || {})[pid];
        return Math.max(1, Math.round(qty || 1));
    }

    // v3.23-q39 → q45 : helpers isSequentialMode / canAddMoreMeasures /
    // onAddOneMeasure droppés. Le mode séquentiel était un workaround
    // pour l'ancienne sémantique fausse de "Contrôle par pièce". Avec
    // piece_index, les pièces sont déjà des lignes pré-créées.

    // v3.23-q4+q6 / v3.23-q40 / v3.23-q45 / v19.0.31.0.17 : helpers de rendu
    // par section.
    // Les session lines sont déjà multipliées par bom_qty quand
    // pg.positions_are_separate_parts (1 line par pièce physique + piece_index).
    // 3 modes de rendu :
    //   1. PG non-isSeparate → mode classique : 1 row par line.
    //   2. PG isSeparate + compact_pieces_on_single_row (défaut) → mode
    //      COMPACT : 1 row par CRITÈRE (= template_line). Les N pièces
    //      partagent la même row, leurs measures sont dans `pieceCells`
    //      pour rendu côte à côte dans la cellule SAISIE. Verdict consolidé
    //      affiché en mode "lot" sur la 1ère row du PG (rowspan).
    //   3. PG isSeparate + !compact_pieces_on_single_row → mode DÉTAILLÉ
    //      legacy : group lines by piece_index, 1 row par pièce × critère,
    //      verdict par pièce avec rowspan. Utile pour métrologie pièce
    //      par pièce.
    getRowsForSection(section) {
        const rows = [];
        const verdictPriority = { none: 0, keep: 1, repair: 2, replace: 3 };
        const worstVerdict = (verdicts) => {
            let best = "none", bestP = 0;
            for (const v of verdicts) {
                const p = verdictPriority[v] || 0;
                if (p > bestP) { bestP = p; best = v; }
            }
            return best;
        };
        for (const pg of (section.product_groups || [])) {
            if (pg.is_catchall) continue;
            const isSeparate = !!pg.positions_are_separate_parts;
            // v19.0.31.0.57 : le toggle compact_pieces_on_single_row est dropé.
            // Le mode COMPACT est désormais toujours actif quand le PG est en
            // "Contrôle par pièce" (= positions_are_separate_parts=True).
            const compact = isSeparate;
            // Collect all session lines flat across subsections
            const lines = [];
            for (const sub of (pg.subsections || [])) {
                for (const line of (sub.lines || [])) {
                    lines.push({ sub, line });
                }
            }
            const pgRows = [];
            if (compact && lines.length > 0) {
                // v19.0.31.0.17 — Mode COMPACT : grouper les lines par
                // critère (= template_line_id). Chaque row porte le critère
                // et la liste ordonnée des pièces (`pieceCells`) avec leur
                // measure pour rendu côte à côte. Fallback sur line.name+
                // sub.id si template_line_id absent (cas legacy).
                const byCriterion = new Map();
                const order = [];
                for (const { sub, line } of lines) {
                    const key = line.template_line_id
                        ? `tl-${line.template_line_id[0]}`
                        : `name-${sub.id}-${line.name}`;
                    if (!byCriterion.has(key)) {
                        byCriterion.set(key, { sub, items: [] });
                        order.push(key);
                    }
                    byCriterion.get(key).items.push({ line });
                }
                // v19.0.31.0.57 — Calcul d'un verdict consolidé PAR PIÈCE
                // (P1..PN). Pour chaque pièce physique on agrège les verdicts
                // de toutes ses measures sur tous les critères du PG ; le
                // VERDICT PRODUIT en colonne droite affiche N badges côte à
                // côte (1 par pièce), pas un verdict consolidé global.
                const pieceVerdictMap = new Map(); // pieceIndex -> [verdicts]
                for (const { line } of lines) {
                    const pi = line.piece_index || 1;
                    if (!pieceVerdictMap.has(pi)) pieceVerdictMap.set(pi, []);
                    // 1) verdict figé de la ligne (override manuel via pill
                    //    ou auto-calculé par engine.control.line)
                    if (line.verdict && line.verdict !== "none") {
                        pieceVerdictMap.get(pi).push(line.verdict);
                    }
                    // 2) measure_verdict de chaque measure (cas où la ligne
                    //    n'a pas encore propagé son verdict mais des mesures
                    //    sont déjà saisies)
                    for (const m of (line.measures || [])) {
                        if (m.measure_verdict && m.measure_verdict !== "none") {
                            pieceVerdictMap.get(pi).push(m.measure_verdict);
                        }
                    }
                }
                const piecesSorted = [...pieceVerdictMap.keys()].sort((a, b) => a - b);
                const pieceVerdicts = piecesSorted.map((pi) => ({
                    pieceIndex: pi,
                    pieceLabel: this.getPositionLabel(pg, pi),
                    verdict: worstVerdict(pieceVerdictMap.get(pi) || []),
                }));
                for (const key of order) {
                    const { sub, items } = byCriterion.get(key);
                    // Trier par piece_index croissant pour rendu stable
                    items.sort((a, b) => (a.line.piece_index || 1)
                        - (b.line.piece_index || 1));
                    const repr = items[0].line;
                    const pieceCells = items.map(({ line }) => ({
                        line,
                        pieceIndex: line.piece_index || 1,
                        pieceLabel: this.getPositionLabel(pg, line.piece_index || 1),
                        measure: (line.measures && line.measures[0]) || null,
                        measures: line.measures || [],
                    }));
                    pgRows.push({
                        pg, sub,
                        // Représentant pour le nom du critère / input_type /
                        // options. Tous les items partagent le même template_line
                        // donc input_type, options et name sont identiques.
                        line: repr,
                        measures: repr.measures || [],
                        measure: (repr.measures && repr.measures[0]) || null,
                        pieceCells,
                        compactPieces: true,
                        // v19.0.31.0.57 : verdict par pièce (P1..PN), rendu
                        // en N badges horizontaux dans la cellule VERDICT
                        // PRODUIT (rowspan = pgRowCount).
                        pieceVerdicts,
                        consolidatedVerdict: pg.consolidated_verdict,
                        isFirstInPosition: false,
                        positionRowCount: 0,
                        // v19.0.31.0.63 — Mode compact : la row groupe N pieces
                        // physiques sous 1 seul critère. Pour que le scroll
                        // vers une line incomplète (ID d'une piece individuelle)
                        // trouve sa row de rendu, on expose la liste complète
                        // des line.id agrégés. Le scroll utilise
                        // `[data-line-ids~="X"]` en fallback.
                        lineIds: items.map(({ line }) => line.id),
                    });
                }
            } else if (isSeparate && lines.length > 0) {
                // v3.23-q45 — Mode DÉTAILLÉ : group session lines by
                // piece_index. Chaque pièce a son propre verdict consolidé
                // (pire-cas de ses measures sur toutes les lines).
                const byPiece = new Map();
                for (const { sub, line } of lines) {
                    const pi = line.piece_index || 1;
                    if (!byPiece.has(pi)) byPiece.set(pi, []);
                    byPiece.get(pi).push({ sub, line });
                }
                const pieces = [...byPiece.keys()].sort((a, b) => a - b);
                for (const pi of pieces) {
                    const items = byPiece.get(pi);
                    // Verdict consolidé pièce = pire-cas des measure_verdict
                    const pieceVerdicts = [];
                    for (const { line } of items) {
                        for (const m of (line.measures || [])) {
                            if (m.measure_verdict) {
                                pieceVerdicts.push(m.measure_verdict);
                            }
                        }
                    }
                    const consolidated = worstVerdict(pieceVerdicts);
                    const positionRows = items.map(({ sub, line }) => ({
                        pg, sub, line,
                        measure: line.measures[0] || null,
                        measures: line.measures || [],
                        position: pi,  // = piece_index (réutilise l'alias)
                        positionLabel: this.getPositionLabel(pg, pi),
                        consolidatedVerdict: consolidated,
                        compactPieces: false,
                    }));
                    positionRows.forEach((r, idx) => {
                        r.isFirstInPosition = (idx === 0);
                        r.positionRowCount = positionRows.length;
                    });
                    pgRows.push(...positionRows);
                }
            } else {
                // Mode classique : 1 row par line, sans piece grouping.
                for (const { sub, line } of lines) {
                    pgRows.push({
                        pg, sub, line,
                        measures: line.measures || [],
                        measure: line.measures[0] || null,
                        isFirstInPosition: false,
                        positionRowCount: 0,
                        consolidatedVerdict: pg.consolidated_verdict,
                        compactPieces: false,
                    });
                }
            }
            pgRows.forEach((r, idx) => {
                r.isFirstInGroup = (idx === 0);
                r.isLastInGroup = (idx === pgRows.length - 1);
                r.pgRowCount = pgRows.length;
            });
            rows.push(...pgRows);
        }
        return rows;
    }

    // v3.23-q40 : label de la position pour les PG "Contrôle par pièce".
    // Ex: "Piston 1", "Piston 2"... basé sur le nom produit BOM.
    getPositionLabel(pg, position) {
        const productName = (pg.product_id && pg.product_id[1]) || pg.name || "Pièce";
        // Nettoyer le SKU prefix entre crochets si présent : "[XXX] Nom" → "Nom"
        const clean = productName.replace(/^\[[^\]]+\]\s*/, "").trim();
        return `${clean} ${position}`;
    }

    getSimpleRowsForSection(section) {
        return this.getRowsForSection(section);
    }

    getMultiPositionBlocksForSection(section) {
        // v3.23-q4 : retourne [] — multi-pos désormais intégré dans la table principale
        return [];
    }

    // Indique si la ligne courante du tableau partage le même PG que la précédente
    // (utilisé pour l'indentation visuelle "↳" / cellule vide).
    isSameProductAsPrevious(rows, index) {
        if (index === 0) return false;
        const prev = rows[index - 1];
        const curr = rows[index];
        return prev.pg.id === curr.pg.id;
    }

    // Compteur produits/saisis par section pour le bandeau titre.
    getSectionCounters(section) {
        let products = 0;
        let saisi = 0;
        for (const pg of (section.product_groups || [])) {
            if (pg.is_catchall) continue;
            products += 1;
            // Considère le produit "saisi" si au moins une de ses lignes a un verdict
            const hasVerdict = (pg.subsections || []).some(
                (sub) => (sub.lines || []).some(
                    (l) => l.verdict && l.verdict !== "none"
                )
            );
            if (hasVerdict) saisi += 1;
        }
        return { products, saisi };
    }

    // Filtre catchall via state.catchallSearch
    getFilteredCatchallLines() {
        const filter = (this.state.catchallSearch || "").toLowerCase().trim();
        if (!filter) return this.state.catchall;
        return this.state.catchall.filter((line) =>
            (line.name || "").toLowerCase().includes(filter)
        );
    }

    onCatchallSearchInput(ev) {
        this.state.catchallSearch = ev.target.value || "";
    }

    // v19.0.29.0.27 — collapse/expand + search par catchall (par section).
    // Catchall arrivent collapsed par défaut. Click sur le band toggle.
    isCatchallCollapsed(sectionId) {
        const key = sectionId == null ? "_global_" : String(sectionId);
        // Default true (collapsed). Toggled to false manually.
        return this.state.catchallCollapsed[key] !== false;
    }

    toggleCatchallCollapsed(sectionId) {
        const key = sectionId == null ? "_global_" : String(sectionId);
        this.state.catchallCollapsed[key] = !this.isCatchallCollapsed(sectionId);
    }

    getFilteredSectionCatchallLines(section) {
        const key = String(section.id);
        const filter = (this.state.catchallSearchBySection[key] || "")
            .toLowerCase().trim();
        const lines = section.catchallLines || [];
        if (!filter) return lines;
        return lines.filter((line) =>
            (line.name || "").toLowerCase().includes(filter)
        );
    }

    onSectionCatchallSearchInput(sectionId, ev) {
        const key = String(sectionId);
        this.state.catchallSearchBySection[key] = ev.target.value || "";
    }

    getSectionCatchallSearch(sectionId) {
        const key = String(sectionId);
        return this.state.catchallSearchBySection[key] || "";
    }

    // v19.0.29.0.29 — couleur du bandeau catchall = worst verdict des lignes.
    // Toutes keep → "keep" (vert) ; 1 replace → "replace" (rouge) ; etc.
    // "none" = aucune saisie → bandeau orange par défaut (catchall neutre).
    catchallWorstVerdict(lines) {
        if (!lines || lines.length === 0) return "none";
        const priority = { none: 0, keep: 1, repair: 2, replace: 3 };
        let best = "none", bestP = 0;
        for (const line of lines) {
            const v = line.verdict || "none";
            const p = priority[v] || 0;
            if (p > bestP) { bestP = p; best = v; }
        }
        // Si toutes les lignes sont en "none" mais qu'il y en a, on garde
        // "none" (= bandeau orange catchall standard).
        return best;
    }

    getVerdictDecoration(verdict) {
        switch (verdict) {
            case "keep": return "text-success";
            case "repair": return "text-warning";
            case "replace": return "text-danger";
            default: return "text-muted";
        }
    }

}


registry.category("view_widgets").add(
    "engine_control_session_structure",
    {
        component: EngineControlSessionStructure,
        extractProps: ({ attrs }) => ({
            session_id_path: (attrs && attrs.session_id_path) || null,
        }),
    },
);
