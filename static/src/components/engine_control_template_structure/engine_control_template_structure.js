/** @odoo-module **/
/**
 * v3.23-i : Custom OWL widget pour l'éditeur de structure des templates
 * engine.control.*. Render les sections en cards visuellement empilées, avec
 * sous-tableaux nested et tables de lignes inline. Tout en édition live via
 * RPC ORM (pas de save-cycle Odoo classique).
 */
import { Component, useState, onWillStart, onWillUpdateProps, useEffect, onWillUnmount, useRef } from "@odoo/owl";
import { registry } from "@web/core/registry";
import { useService } from "@web/core/utils/hooks";
import { useSortable } from "@web/core/utils/sortable_owl";
import { _t } from "@web/core/l10n/translation";
// v3.23-q30 : AddMultiposDialog import retiré (bouton "+ Ajouter un bloc
// multi-positions" droppé : le N positions se gère directement via le
// champ 'Pos' inline sur chaque ligne mesure).
import { AddLineDialog } from "./add_line_dialog";


const INPUT_TYPE_OPTIONS = [
    ["measure", "Mesure (mm/Nm/mbar...)"],
    ["selection", "keep / repair / replace"],
    ["boolean", "GO / NO-GO"],
    ["text", "Commentaire libre"],
    ["photo", "Photo"],
];

const TARGET_MODE_OPTIONS = [
    ["specific_products", "Produits BOM spécifiques"],
    ["motor_lot", "Lot moteur entier"],
    ["catchall", "Catch-all (diag seulement)"],
];

const POSITIONS_MODE_OPTIONS = [
    ["single", "1 position globale"],
    ["fixed", "N positions hardcoded"],
];

// v3.23-q13 : unités fréquentes pour les tolérances mesure
const UNIT_OPTIONS = ["mm", "µm", "cm", "micron", "mbar", "Nm", "°C", "bar"];


export class EngineControlTemplateStructure extends Component {
    static template = "octavize_check_engine.EngineControlTemplateStructure";
    static props = {
        "*": true,
    };

    setup() {
        this.orm = useService("orm");
        this.notification = useService("notification");
        this.dialog = useService("dialog");
        this.state = useState({
            sections: [],
            // v3.24-n (2026-05-15) : rename `operations` (engine.workorder.operation
            // dropé) → `controlTypes` (engine.control.type filtrés rectif_*).
            controlTypes: [],
            bomProducts: [],
            bomQtyByProduct: {},  // v3.23-q38
            loading: true,
            saving: false,
            // v3.23-p : combo state pour les dropdowns recherche product_id /
            // rectif_control_type_id sur product_group. Une seule combo ouverte
            // à la fois (clé = "pg-<id>-<field>"). search = filtre courant.
            openCombo: null,
            comboSearch: "",
            // v3.23-q10+q18 : pile d'undo riche (max 20 actions).
            // Chaque entrée : { type, label, ... payload selon le type }
            // - delete : { type: "delete", label, model, payload (JSON dump), parent_id }
            // - update : { type: "update", label, model, recordId, field, oldValue }
            // - add    : { type: "add",    label, model, recordId }
            undoStack: [],
        });
        this.UNDO_MAX = 20;
        // Constants exposed to template
        this.INPUT_TYPE_OPTIONS = INPUT_TYPE_OPTIONS;
        this.TARGET_MODE_OPTIONS = TARGET_MODE_OPTIONS;
        this.POSITIONS_MODE_OPTIONS = POSITIONS_MODE_OPTIONS;
        this.UNIT_OPTIONS = UNIT_OPTIONS;

        // v3.23-q20 : drag-and-drop natif via useSortable (3 niveaux scopés).
        // rootContainer = div racine englobant toute la structure éditable,
        // utilisé comme ref commune par les 3 hooks (chacun filtre par
        // sélecteur + groupSelector pour rester scopé à son niveau).
        this.rootRef = useRef("rootContainer");

        // v3.23-r4 : applyChangeOnDrop reste FALSE (defaut). useSortable ne
        // touche pas au DOM, et on calcule le nouvel ordre depuis
        // previous/next du DropParams. Sinon OWL réconcilie mal la mutation
        // externe et duplique/mélange le contenu des inputs.
        useSortable({
            ref: this.rootRef,
            elements: ".o_engine_sortable_section",
            handle: ".o_engine_section_handle",
            groups: "[data-section-group]",
            connectGroups: false,
            cursor: "grabbing",
            placeholderClasses: ["o_engine_drop_placeholder"],
            onDrop: (params) => this._onSectionDrop(params),
        });

        useSortable({
            ref: this.rootRef,
            elements: ".o_engine_sortable_pg",
            handle: ".o_engine_pg_handle",
            groups: "[data-pg-group]",
            connectGroups: false,
            cursor: "grabbing",
            placeholderClasses: ["o_engine_drop_placeholder"],
            onDrop: (params) => this._onPGDrop(params),
        });

        useSortable({
            ref: this.rootRef,
            elements: ".o_engine_sortable_row",
            handle: ".o_engine_line_handle",
            groups: ".o_engine_sortable_pg",
            connectGroups: false,
            cursor: "grabbing",
            placeholderClasses: ["o_engine_drop_placeholder"],
            onDrop: (params) => this._onLineDrop(params),
        });

        onWillStart(async () => {
            await this.reload();
        });
        // v3.23-q18 : raccourci clavier Ctrl+Z / Cmd+Z pour undo
        useEffect(
            () => {
                const handler = (ev) => {
                    if ((ev.ctrlKey || ev.metaKey) && ev.key === "z" && !ev.shiftKey) {
                        if (this.state.undoStack.length > 0) {
                            ev.preventDefault();
                            this.undoLastAction();
                        }
                    }
                };
                window.addEventListener("keydown", handler);
                return () => window.removeEventListener("keydown", handler);
            },
            () => [],
        );
        // v3.23-p : useEffect réactif sur la signature du scope (bom_id +
        // motor_*_ids + state). Re-trigger reload() automatique dès qu'un
        // de ces fields change sur la form record, même sans navigation.
        useEffect(
            () => {
                const sig = this._extractScopeSignature(this.props);
                const tplId = this._extractTemplateId(this.props);
                // v19.0.38.31.1 — recharger AUSSI quand le templateId change
                // (ex. nouvel enregistrement : resId null→id après save, scope
                // signature inchangée → l'auto-remplissage serveur n'était pas
                // affiché ; idem fiche type quand standard_template_id se résout).
                if (sig !== this._currentScopeSig
                        || tplId !== this._currentTemplateId) {
                    this._currentScopeSig = sig;
                    this._currentTemplateId = tplId;
                    this.reload();
                }
            },
            () => [this._extractScopeSignature(this.props),
                   this._extractTemplateId(this.props)],
        );
    }

    _extractTemplateId(props) {
        // v19.0.38.31.0 — Widget embarqué sur la fiche TYPE de contrôle : la
        // cible est le MODÈLE STANDARD du type (standard_template_id), pas
        // l'enregistrement courant. Sur la fiche template classique : resId.
        const rec = props?.record;
        if (!rec) {
            return null;
        }
        if (rec.resModel === "engine.control.type") {
            const f = rec.data?.standard_template_id;
            return f ? (f.id || f[0] || null) : null;
        }
        return rec.resId || null;
    }

    _extractScopeSignature(props) {
        // Signature des fields qui impactent le filtre BOM products.
        // v3.23-u : motor_*_ids dropés, signature = bom_id seul + state.
        const rec = props?.record;
        // v19.0.38.31.0 — sur le type : signature = id du standard lié (reload
        // dès qu'il est résolu/chargé).
        if (rec?.resModel === "engine.control.type") {
            return `type|${this._extractTemplateId(props) || ""}`;
        }
        const data = rec?.data || {};
        const bomId = data.bom_id ? (data.bom_id.id || data.bom_id[0] || null) : null;
        const st = data.state || "";
        return `${bomId}|${st}`;
    }

    _extractX2manyIds(field) {
        if (!field) return [];
        if (Array.isArray(field)) return field;
        if (field.currentIds) return [...field.currentIds];
        if (field.records) return field.records.map((r) => r.resId);
        return [];
    }

    get templateId() {
        return this._extractTemplateId(this.props);
    }

    get isReadonly() {
        // v19.0.38.31.0 — sur la fiche type, le squelette standard est toujours
        // éditable (le type n'a pas d'état actif/archivé).
        if (this.props?.record?.resModel === "engine.control.type") {
            return false;
        }
        // v3.23-p : lock UI quand template actif/archivé. Pour modifier,
        // l'admin doit cliquer 'Remettre en brouillon' (header form).
        const state = this.props?.record?.data?.state;
        return ["active", "archived"].includes(state);
    }

    async reload() {
        const tplId = this.templateId;
        if (!tplId) {
            this.state.sections = [];
            this.state.loading = false;
            return;
        }
        // v3.23-p : éviter flicker — loading=true uniquement au premier load.
        // Aux reload suivants, garde l'ancien rendu pendant les requêtes.
        if (this.state.sections.length === 0) {
            this.state.loading = true;
        }
        try {
            // 1. Lis bom_id depuis la form record en mémoire (pas DB) —
            // permet de filtrer LIVE les products dès que l'admin change la
            // BOM, sans avoir à save d'abord.
            // v3.23-u : motor_*_ids dropés, on lit juste bom_id.
            const recData = this.props?.record?.data || {};
            const bomId = recData.bom_id
                ? (recData.bom_id.id || recData.bom_id[0] || null)
                : null;
            // v3.24-b : flag verdict_on_lines depuis le type de contrôle.
            // Drive l'affichage des champs (verdict, marge rectif, etc.).
            const verdictOnLines = !!recData.control_type_verdict_on_lines;
            this.state.verdictOnLines = verdictOnLines;

            const [controlTypes, sections, productGroups, subsections, lines] =
                await Promise.all([
                    // v3.24-n (2026-05-15) : engine.workorder.operation dropé.
                    // Charge les engine.control.type rectif_* (Bloc/Culasse/Vilo).
                    this.orm.searchRead(
                        "engine.control.type",
                        [["code", "in", ["rectif_bloc", "rectif_culasse", "rectif_vilebrequin"]]],
                        ["id", "name", "code"],
                    ),
                    this.orm.searchRead(
                        "engine.control.template.section",
                        [["template_id", "=", tplId]],
                        ["id", "name", "sequence", "parent_id",
                         "source_bom_id", "source_bom_line_id"],
                        { order: "sequence, id" },
                    ),
                    this.orm.searchRead(
                        "engine.control.template.product_group",
                        [["template_id", "=", tplId]],
                        [
                            "id", "name", "sequence", "section_id",
                            "product_id", "rectif_control_type_id", "is_catchall",
                            "positions_are_separate_parts",  // v3.23-q37
                            // v19.0.31.0.58 : compact_pieces_on_single_row DROPÉ.
                        ],
                        { order: "sequence, id" },
                    ),
                    this.orm.searchRead(
                        "engine.control.template.subsection",
                        [["template_id", "=", tplId]],
                        [
                            "id", "name", "sequence", "section_id",
                            "product_group_id", "input_type", "positions_mode",
                            "positions_count_fixed", "position_label_template",
                        ],
                        { order: "sequence, id" },
                    ),
                    this.orm.searchRead(
                        "engine.control.template.line",
                        [["template_id", "=", tplId]],
                        [
                            "id", "name", "sequence", "subsection_id", "unit",
                            "input_type",  // v3.23-q23 : porté par la ligne
                            "tolerance_keep_min", "tolerance_keep_max",
                            "tolerance_repair_min", "tolerance_repair_max",
                            "tolerance_nominal", "tolerance_unit",
                            // v3.24-t : drop `required` (Boolean computed)
                            // au profit de `required_min` (Integer).
                            "required_min",
                            // v19.0.38.185.0 : override de positions PAR LIGNE
                            // (0 = hérite du sous-tableau).
                            "positions_count",
                            "product_id",
                        ],
                        { order: "sequence, id" },
                    ),
                ]);

            // 2. Charger les produits BOM cibles pour dropdown product_id.
            // v29.0.4 (2026-05-19) : double source —
            //   (a) bom_line_ids_available = TOUTE la cascade phantom du
            //       template (fallback si section sans source_bom_id)
            //   (b) bom_line_scope_by_section = {section_id: [bom_line_ids]}
            //       pour scope précis par section (= sub-BOM phantom)
            // Le picker du PG utilise (b) si sa section a source_bom_id,
            // sinon fallback (a).
            let bomProducts = [];
            let bomScopeBySection = {};
            const bomQtyByProduct = {};
            const productByBomLine = {};  // bom_line_id -> product_id (pour scope filter)
            if (tplId) {
                const [tplData] = await this.orm.read(
                    "engine.control.template",
                    [tplId],
                    ["bom_line_ids_available", "bom_line_scope_by_section"],
                );
                const bomLineIds = (tplData && tplData.bom_line_ids_available) || [];
                bomScopeBySection = (tplData && tplData.bom_line_scope_by_section) || {};
                if (bomLineIds.length) {
                    const bomLines = await this.orm.searchRead(
                        // v19.0.38.31.2 — drop mrp : mrp.bom.line → engine.bom.line.
                        // Lire mrp.bom.line (inexistant) faisait échouer le chargement
                        // → bomProducts vide → fallback catalogue ENTIER au picker.
                        "engine.bom.line",
                        [["id", "in", bomLineIds]],
                        ["product_id", "product_qty"],
                    );
                    const productIds = [...new Set(
                        bomLines.filter((b) => b.product_id).map((b) => b.product_id[0])
                    )];
                    // Aggrege qty cumul cascade par product + index bom_line→product
                    for (const bl of bomLines) {
                        if (!bl.product_id) continue;
                        const pid = bl.product_id[0];
                        productByBomLine[bl.id] = pid;
                        bomQtyByProduct[pid] = (bomQtyByProduct[pid] || 0)
                            + (bl.product_qty || 1);
                    }
                    if (productIds.length) {
                        bomProducts = await this.orm.searchRead(
                            "product.product", [["id", "in", productIds]],
                            ["id", "display_name", "tracking"],  // v19.0.29.0.30 : tracking pour auto-coche "Contrôle par pièce"
                            { order: "default_code, id" },
                        );
                    }
                }
            }
            this.state.bomQtyByProduct = bomQtyByProduct;
            this.state.bomScopeBySection = bomScopeBySection;
            this.state.productByBomLine = productByBomLine;
            // Fallback ultime : tous les products (limit pour ne pas overcharger)
            if (!bomProducts.length) {
                bomProducts = await this.orm.searchRead(
                    "product.product", [], ["id", "display_name", "tracking"],
                    { order: "default_code, id", limit: 500 },
                );
            }
            // Tri client final (display_name est computed non-stored côté SQL)
            bomProducts.sort((a, b) =>
                (a.display_name || "").localeCompare(b.display_name || "")
            );

            // 3. Count options per line
            const lineIds = lines.map((l) => l.id);
            if (lineIds.length) {
                const optCounts = await this.orm.call(
                    "engine.control.template.option", "read_group", [],
                    {
                        domain: [["line_id", "in", lineIds]],
                        fields: ["line_id"],
                        groupby: ["line_id"],
                    },
                );
                const countByLine = {};
                for (const c of optCounts) {
                    if (c.line_id) countByLine[c.line_id[0]] = c.line_id_count;
                }
                for (const line of lines) {
                    line.option_count = countByLine[line.id] || 0;
                }
            }

            // 4. Build 4-level tree : section → product_group → subsection → line
            // Attach lines to subsections + compute position_count/labels
            for (const sub of subsections) {
                sub.lines = lines.filter(
                    (l) => l.subsection_id && l.subsection_id[0] === sub.id,
                );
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
                // v19.0.38.185.0 : "Pts" effectif PAR LIGNE. positions_count
                // (override ligne) prime sur le compte du sous-tableau ; 0 =
                // hérite. C'est ce qui rend le « Pts » indépendant entre
                // lignes voisines d'un même sous-tableau.
                for (const line of sub.lines) {
                    line.position_count =
                        (line.positions_count && line.positions_count > 0)
                            ? line.positions_count
                            : count;
                }
            }
            // Attach subsections to product_groups
            for (const pg of productGroups) {
                pg.subsections = subsections.filter(
                    (s) => s.product_group_id
                        && s.product_group_id[0] === pg.id,
                );
            }
            // Attach product_groups to sections
            for (const section of sections) {
                section.product_groups = productGroups.filter(
                    (pg) => pg.section_id && pg.section_id[0] === section.id,
                );
                section.children = [];
            }
            // Build section children tree
            const byId = {};
            for (const sec of sections) byId[sec.id] = sec;
            for (const sec of sections) {
                if (sec.parent_id && byId[sec.parent_id[0]]) {
                    byId[sec.parent_id[0]].children.push(sec);
                }
            }
            for (const sec of sections) {
                sec.children.sort(
                    (a, b) => (a.sequence - b.sequence) || (a.id - b.id)
                );
            }
            const rootSections = sections
                .filter((s) => !s.parent_id)
                .sort((a, b) => (a.sequence - b.sequence) || (a.id - b.id));
            this.state.sections = rootSections;
            // v3.24-n (2026-05-15) : `controlTypes` remplace l'ancien `operations`.
            this.state.controlTypes = controlTypes;
            this.state.bomProducts = bomProducts;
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

    // v3.24-p (2026-05-15) : INPUT_TYPE_OPTIONS filtrés selon verdict_on_lines.
    // Pour les types sans verdict (rectif/CQ/garantie), on drop "selection"
    // (pas de keep/repair/replace, juste GO/NO-GO + mesure + texte + photo).
    get INPUT_TYPE_OPTIONS_VISIBLE() {
        if (this.state.verdictOnLines) return INPUT_TYPE_OPTIONS;
        return INPUT_TYPE_OPTIONS.filter(([code]) => code !== "selection");
    }

    // ─── v3.23-q4 : tout dans la table principale (single + multi-pos) ──
    getSimpleRowsForSection(section) {
        const rows = [];
        for (const pg of (section.product_groups || [])) {
            if (pg.is_catchall) continue;
            for (const sub of (pg.subsections || [])) {
                for (const line of (sub.lines || [])) {
                    rows.push({ pg, sub, line });
                }
            }
        }
        return rows;
    }

    getMultiPositionBlocksForSection(section) {
        // v3.23-q4 : drop blocs séparés
        return [];
    }

    isSameProductAsPrevious(rows, index) {
        if (index === 0) return false;
        return rows[index - 1].pg.id === rows[index].pg.id;
    }

    // ─── v3.23-q3 : mini-modal OWL pour ajouter contrôle / bloc multi-pos ──
    promptAddSimpleLine(section, defaultProductId = false, defaultProductName = "") {
        this.dialog.add(AddLineDialog, {
            sectionId: section.id,
            sectionName: section.name || "",
            bomProducts: this.state.bomProducts || [],
            // v3.24-n (2026-05-15) : prop `operations` renommée en `controlTypes`
            // (engine.workorder.operation dropé, remplacé par engine.control.type).
            controlTypes: this.state.controlTypes || [],
            defaultProductId: defaultProductId,
            defaultProductName: defaultProductName,
            // v3.24-p (2026-05-15) : drive l'UI dialog (drop selection,
            // masque sélecteurs produit + op rectif) si verdict_on_lines=false.
            verdictOnLines: !!this.state.verdictOnLines,
            onConfirm: async (vals) => {
                await this._withSaving(async () => {
                    await this.orm.call(
                        "engine.control.template.section",
                        "add_simple_line",
                        [[section.id], vals],
                    );
                    await this.reload();
                });
            },
        });
    }

    // Bouton "+ Sur ce produit" : ajoute directement une ligne dans le PG
    // courant (= même product_id) sans passer par le wizard. Le user édite
    // ensuite le nom + type + tolérances inline. Si user veut un autre
    // produit, il utilise le gros bouton "+ Ajouter un contrôle" en bas
    // de section qui ouvre le wizard normal.
    async addLineForProduct(section, productId, productName, sourceInputType) {
        // v3.24-p : default input_type = boolean si verdict_on_lines=false
        // (et force product_id=false, pas de rattachement produit).
        const verdictOn = !!this.state.verdictOnLines;
        const fallbackType = verdictOn ? "selection" : "boolean";
        const safeInputType = (sourceInputType === "selection" && !verdictOn)
            ? "boolean" : (sourceInputType || fallbackType);
        const vals = {
            product_id: verdictOn ? (productId || false) : false,
            name: _t("Nouveau contrôle"),
            input_type: safeInputType,
            // v3.24-t : default required_min=1 (= au moins 1 position saisie).
            required_min: 1,
        };
        await this._withSaving(async () => {
            await this.orm.call(
                "engine.control.template.section",
                "add_simple_line",
                [[section.id], vals],
            );
            await this.reload();
        });
    }

    // Compat : ancien nom (utilisé par les anciens templates compilés)
    promptAddSimpleLineForProduct(section, productId, productName) {
        // Fallback wizard si jamais appelé
        this.promptAddSimpleLine(section, productId, productName);
    }

    // v3.23-q30 : promptAddMultiposBlock retiré (cf import AddMultiposDialog).
    // La méthode backend add_multipos_block reste pour back-compat si on
    // veut ré-exposer le bouton plus tard.

    async addLineToMetroBlock(block) {
        // Pour les cotes de bloc multi-pos, simple input suffit (1 champ nom)
        const name = window.prompt(
            _t("Nom de la cote à ajouter ?"),
            _t("Nouvelle cote"),
        );
        if (!name || !name.trim()) return;
        await this._withSaving(async () => {
            await this.orm.create("engine.control.template.line", [{
                subsection_id: block.sub.id,
                name: name.trim(),
                unit: "mm",
                tolerance_unit: "mm",
                // v3.24-t : default required_min=0 (cote multipos optionnelle).
                required_min: 0,
            }]);
            await this.reload();
        });
    }

    moveLineRow(row, rows, direction) {
        // rows = liste plate de la section. Trouve voisin dans le MÊME PG
        // d'abord (ordre des subsections OK), sinon dans la section.
        const idx = rows.findIndex((r) => r.line.id === row.line.id);
        if (idx < 0) return;
        const targetIdx = direction === "up" ? idx - 1 : idx + 1;
        if (targetIdx < 0 || targetIdx >= rows.length) return;
        const neighbor = rows[targetIdx];
        // Si voisin dans le même PG+subsection : swap sequence de template.line
        if (row.sub.id === neighbor.sub.id) {
            return this._moveItem("subsection", row.line, neighbor.sub.lines, direction)
                .catch(() => {})
                .finally(() => {
                    // Use generic _moveItem with model template.line directly
                });
        }
        // Sinon : tentative simple swap sur line.sequence
        return this._moveItem("template_line", row.line, [row.line, neighbor.line], direction);
    }

    // ─── Helper : cleanup preview sessions blocking cascade delete ────
    async _cleanupBlockingSessions(templateLineIds) {
        // engine.control.line.template_line_id ondelete=restrict bloque les
        // suppressions de template.line tant qu'une session y réfère.
        // Strategy : delete preview sessions liées (cascade leur control.line),
        // raise error si sessions non-preview.
        if (!templateLineIds.length) return true;
        const sessionLines = await this.orm.searchRead(
            "engine.control.line",
            [["template_line_id", "in", templateLineIds]],
            ["session_id"],
        );
        const sessionIds = [...new Set(
            sessionLines.map((sl) => sl.session_id && sl.session_id[0]).filter(Boolean)
        )];
        if (!sessionIds.length) return true;
        const sessions = await this.orm.searchRead(
            "engine.control.session",
            [["id", "in", sessionIds]],
            ["id", "is_preview", "state", "name"],
        );
        const previewIds = sessions.filter((s) => s.is_preview).map((s) => s.id);
        const realSessions = sessions.filter((s) => !s.is_preview);
        if (realSessions.length > 0) {
            const names = realSessions.map((s) => s.name).join(", ");
            this.notification.add(
                _t("Impossible de supprimer : %s contrôle(s) en cours/validé(s) référencent cette structure : %s. " +
                   "Utilise 'Nouvelle version' du template pour modifier sans casser l'historique.").replace("%s", realSessions.length).replace("%s", names),
                { type: "warning", sticky: true },
            );
            return false;
        }
        if (previewIds.length > 0) {
            await this.orm.unlink("engine.control.session", previewIds);
        }
        return true;
    }

    async _findTemplateLinesIn(model, recordIds) {
        // Returns template.line ids inside the given section/product_group/subsection records.
        if (model === "engine.control.template.section") {
            // v3.23-q5 : récursif via child_of pour inclure toutes les sections
            // descendantes (CULASSEs → CULASSE B1 → ...) et leurs subsections.
            const allSections = await this.orm.searchRead(
                "engine.control.template.section",
                [["id", "child_of", recordIds]],
                ["id"],
            );
            const allSecIds = allSections.map((s) => s.id);
            if (!allSecIds.length) return [];
            const subs = await this.orm.searchRead(
                "engine.control.template.subsection",
                [["section_id", "in", allSecIds]],
                ["id"],
            );
            const subIds = subs.map((s) => s.id);
            if (!subIds.length) return [];
            const tlines = await this.orm.searchRead(
                "engine.control.template.line",
                [["subsection_id", "in", subIds]],
                ["id"],
            );
            return tlines.map((t) => t.id);
        }
        if (model === "engine.control.template.product_group") {
            const subs = await this.orm.searchRead(
                "engine.control.template.subsection",
                [["product_group_id", "in", recordIds]],
                ["id"],
            );
            const subIds = subs.map((s) => s.id);
            if (!subIds.length) return [];
            const tlines = await this.orm.searchRead(
                "engine.control.template.line",
                [["subsection_id", "in", subIds]],
                ["id"],
            );
            return tlines.map((t) => t.id);
        }
        if (model === "engine.control.template.subsection") {
            const tlines = await this.orm.searchRead(
                "engine.control.template.line",
                [["subsection_id", "in", recordIds]],
                ["id"],
            );
            return tlines.map((t) => t.id);
        }
        if (model === "engine.control.template.line") {
            return recordIds;
        }
        return [];
    }

    // ─── Actions Sections ─────────────────────────────────────────────
    async addSection(parentId = null) {
        await this._withSaving(async () => {
            const siblings = this.state.sections.filter((s) => {
                const sp = s.parent_id ? s.parent_id[0] : null;
                return sp === parentId;
            }).length;
            const seq = (siblings + 1) * 10;
            const vals = {
                template_id: this.templateId,
                name: _t("Nouveau tableau"),
                sequence: seq,
            };
            if (parentId) vals.parent_id = parentId;
            await this.orm.create("engine.control.template.section", [vals]);
            await this.reload();
        });
    }

    async addChildSection(parentId) {
        return this.addSection(parentId);
    }

    async deleteSection(id) {
        if (!window.confirm(_t("Supprimer ce tableau et tout son contenu ?"))) return;
        await this._withSaving(async () => {
            // v3.23-q10 : snapshot avant delete pour undo
            await this._snapshotBeforeDelete("engine.control.template.section", id);
            const tlineIds = await this._findTemplateLinesIn(
                "engine.control.template.section", [id],
            );
            const ok = await this._cleanupBlockingSessions(tlineIds);
            if (!ok) return;
            await this.orm.unlink("engine.control.template.section", [id]);
            await this.reload();
        });
    }

    // v3.23-q18 : pile d'undo riche (deletes + updates + adds)
    _pushUndo(entry) {
        this.state.undoStack.push(entry);
        // Cap à UNDO_MAX (évite explosion mémoire)
        if (this.state.undoStack.length > this.UNDO_MAX) {
            this.state.undoStack.shift();
        }
    }

    // Helper conservé v3.23-q10 : snapshot avant delete + push à la pile undo.
    async _snapshotBeforeDelete(model, recordId) {
        try {
            const payload = await this.orm.call(
                "engine.control.template", "dump_subtree",
                [[this.templateId], model, recordId],
            );
            if (payload) {
                let parentId = null;
                if (model === "engine.control.template.product_group") {
                    const [pg] = await this.orm.read(model, [recordId], ["section_id"]);
                    parentId = pg?.section_id ? pg.section_id[0] : null;
                } else if (model === "engine.control.template.subsection") {
                    const [sub] = await this.orm.read(model, [recordId], ["product_group_id"]);
                    parentId = sub?.product_group_id ? sub.product_group_id[0] : null;
                } else if (model === "engine.control.template.line") {
                    const [line] = await this.orm.read(model, [recordId], ["subsection_id"]);
                    parentId = line?.subsection_id ? line.subsection_id[0] : null;
                }
                this._pushUndo({
                    type: "delete",
                    label: _t("Suppression : ") + (payload.name || _t("(sans nom)")),
                    model: model,
                    payload: payload,
                    parent_id: parentId,
                });
            }
        } catch (err) {
            console.warn("Snapshot failed", err);
        }
    }

    async undoLastAction() {
        if (!this.state.undoStack.length) return;
        const entry = this.state.undoStack.pop();
        await this._withSaving(async () => {
            try {
                if (entry.type === "delete") {
                    await this.orm.call(
                        "engine.control.template", "restore_subtree",
                        [[this.templateId], entry.payload, entry.parent_id],
                    );
                } else if (entry.type === "update") {
                    await this.orm.write(
                        entry.model, [entry.recordId],
                        { [entry.field]: entry.oldValue },
                    );
                } else if (entry.type === "add") {
                    await this.orm.unlink(entry.model, [entry.recordId]);
                }
                await this.reload();
                this.notification.add(
                    _t("Annulé : ") + entry.label, { type: "success" },
                );
            } catch (err) {
                // Re-push si l'undo a foiré
                this.state.undoStack.push(entry);
                throw err;
            }
        });
    }

    // Backward compat alias (XML peut référencer l'ancien nom)
    async undoLastDeletion() {
        return this.undoLastAction();
    }

    // v3.23-q31 : "Enregistrer" — vide la pile d'undo, fige l'état.
    // Les modifications sont déjà persistées (chaque édition fait un orm.write
    // immédiat). Ce bouton est symétrique de "Annuler" et permet au user de
    // confirmer mentalement qu'il a terminé son lot de modifications.
    confirmAndClearUndo() {
        const count = this.state.undoStack.length;
        if (count === 0) return;
        this.state.undoStack.length = 0;
        this.notification.add(
            _t("Modifications confirmées (%s actions figées).").replace("%s", count),
            { type: "success" },
        );
    }

    async updateSection(id, field, value) {
        const section = this._findSectionInTree(id);
        if (!section) return;
        const oldValue = section[field];
        if (oldValue === value) return;
        await this._withSaving(async () => {
            // v3.23-q18 : capture ancienne valeur dans la pile undo AVANT write
            this._pushUndo({
                type: "update",
                label: _t("Renommage section"),
                model: "engine.control.template.section",
                recordId: id,
                field: field,
                oldValue: oldValue,
            });
            await this.orm.write(
                "engine.control.template.section", [id], { [field]: value },
            );
            // Optimistic local update
            section[field] = value;
        });
    }

    _findSectionInTree(id) {
        const walk = (sections) => {
            for (const sec of sections) {
                if (sec.id === id) return sec;
                const found = walk(sec.children || []);
                if (found) return found;
            }
            return null;
        };
        return walk(this.state.sections);
    }

    // ─── Actions Product Groups (v3.23-p, niv 3) ──────────────────────
    async addProductGroup(sectionId, currentCount) {
        await this._withSaving(async () => {
            const seq = (currentCount + 1) * 10;
            await this.orm.create("engine.control.template.product_group", [{
                section_id: sectionId,
                name: _t("Nouveau produit à contrôler"),
                sequence: seq,
                is_catchall: false,
            }]);
            await this.reload();
        });
    }

    async deleteProductGroup(id) {
        if (!window.confirm(
            _t("Supprimer ce groupe produit et tous ses sous-tableaux ?")
        )) return;
        await this._withSaving(async () => {
            await this._snapshotBeforeDelete("engine.control.template.product_group", id);
            const tlineIds = await this._findTemplateLinesIn(
                "engine.control.template.product_group", [id],
            );
            const ok = await this._cleanupBlockingSessions(tlineIds);
            if (!ok) return;
            await this.orm.unlink("engine.control.template.product_group", [id]);
            await this.reload();
        });
    }

    async updateProductGroup(id, field, value) {
        await this._withSaving(async () => {
            await this.orm.write(
                "engine.control.template.product_group", [id], { [field]: value },
            );
            // v3.23-p : optimistic local update.
            // Pour les M2O (product_id, rectif_control_type_id), reconstruit le
            // tuple [id, display_name] depuis state.bomProducts / controlTypes
            // sinon le badge UI ne se met pas à jour visuellement.
            // v3.24-n (2026-05-15) : rectif_operation_id renommé en
            // rectif_control_type_id, source = state.controlTypes.
            let storedValue = value;
            if (field === "product_id") {
                if (value) {
                    const p = this.state.bomProducts.find((x) => x.id === value);
                    storedValue = p ? [p.id, p.display_name] : [value, ""];
                } else {
                    storedValue = false;
                }
            } else if (field === "rectif_control_type_id") {
                if (value) {
                    const ct = this.state.controlTypes.find((x) => x.id === value);
                    storedValue = ct ? [ct.id, ct.name] : [value, ""];
                } else {
                    storedValue = false;
                }
            }
            const findPg = (sections) => {
                for (const section of sections) {
                    const pg = (section.product_groups || []).find((p) => p.id === id);
                    if (pg) return pg;
                    const pgChild = findPg(section.children || []);
                    if (pgChild) return pgChild;
                }
                return null;
            };
            const pg = findPg(this.state.sections);
            if (pg) pg[field] = storedValue;

            // v19.0.29.0.30 : auto-coche "Contrôle par pièce" si le produit
            // sélectionné est en tracking=serial ET qty BOM > 1. L'admin n'a
            // plus à le cocher manuellement — c'est le comportement attendu
            // par défaut (1 verdict par pièce/serial).
            if (
                field === "product_id" &&
                value &&
                pg &&
                !pg.positions_are_separate_parts
            ) {
                const productData = this.state.bomProducts.find((x) => x.id === value);
                const isSerial = productData && productData.tracking === "serial";
                const bomQty = (this.state.bomQtyByProduct || {})[value] || 1;
                if (isSerial && bomQty > 1) {
                    await this.orm.call(
                        "engine.control.template.product_group",
                        "set_separate_parts",
                        [[pg.id], true],
                    );
                    pg.positions_are_separate_parts = true;
                }
            }
        });
    }

    // ─── Actions Subsections (v3.23-p, niv 4 — saisie) ────────────────
    async addSubsection(productGroupId, currentCount) {
        await this._withSaving(async () => {
            const seq = (currentCount + 1) * 10;
            await this.orm.create("engine.control.template.subsection", [{
                product_group_id: productGroupId,
                name: _t("Nouveau sous-tableau de saisie"),
                sequence: seq,
                input_type: "measure",
                positions_mode: "single",
                position_label_template: "Pos {n}",
            }]);
            await this.reload();
        });
    }

    async deleteSubsection(id) {
        if (!window.confirm(_t("Supprimer ce sous-tableau et toutes ses lignes ?"))) return;
        await this._withSaving(async () => {
            await this._snapshotBeforeDelete("engine.control.template.subsection", id);
            const tlineIds = await this._findTemplateLinesIn(
                "engine.control.template.subsection", [id],
            );
            const ok = await this._cleanupBlockingSessions(tlineIds);
            if (!ok) return;
            await this.orm.unlink("engine.control.template.subsection", [id]);
            await this.reload();
        });
    }

    async updateSubsection(id, field, value) {
        await this._withSaving(async () => {
            await this.orm.write(
                "engine.control.template.subsection", [id], { [field]: value },
            );
            // Reload because some fields affect rendering (e.g. positions_mode)
            await this.reload();
        });
    }

    // ─── Actions Lines ────────────────────────────────────────────────
    // ─── Réordonnancement (v3.23-p) : swap sequence avec voisin ───────
    // Type ∈ {"section", "product_group", "subsection"}. Siblings = liste
    // des items du même parent triée par sequence courante.
    async _moveItem(type, item, siblings, direction) {
        const MODEL_BY_TYPE = {
            section: "engine.control.template.section",
            product_group: "engine.control.template.product_group",
            subsection: "engine.control.template.subsection",
            template_line: "engine.control.template.line",
        };
        const model = MODEL_BY_TYPE[type];
        if (!model) return;
        const sorted = [...siblings].sort(
            (a, b) => (a.sequence - b.sequence) || (a.id - b.id)
        );
        const idx = sorted.findIndex((s) => s.id === item.id);
        if (idx < 0) return;
        const targetIdx = direction === "up" ? idx - 1 : idx + 1;
        if (targetIdx < 0 || targetIdx >= sorted.length) return;
        const neighbor = sorted[targetIdx];
        // Swap sequences. Si égaux, décale légèrement pour ordre stable.
        let mySeq = item.sequence;
        let neighSeq = neighbor.sequence;
        if (mySeq === neighSeq) {
            // Sequences égales : on les espace.
            mySeq = direction === "up" ? neighSeq - 1 : neighSeq + 1;
        } else {
            [mySeq, neighSeq] = [neighSeq, mySeq];
        }
        await this._withSaving(async () => {
            await this.orm.write(model, [item.id], { sequence: mySeq });
            await this.orm.write(model, [neighbor.id], { sequence: neighSeq });
            // Optimistic update + reload pour re-trier
            item.sequence = mySeq;
            neighbor.sequence = neighSeq;
            await this.reload();
        });
    }

    moveSection(section, parentSection, direction) {
        // parentSection = null pour root, sinon section enfant
        const siblings = parentSection
            ? (parentSection.children || [])
            : this.state.sections;
        return this._moveItem("section", section, siblings, direction);
    }

    moveProductGroup(pg, parentSection, direction) {
        const siblings = parentSection.product_groups || [];
        return this._moveItem("product_group", pg, siblings, direction);
    }

    moveSubsection(sub, parentPg, direction) {
        const siblings = parentPg.subsections || [];
        return this._moveItem("subsection", sub, siblings, direction);
    }

    // ─── v3.23-q20 : drag-and-drop natif (useSortable) ────────────────
    // Les 3 handlers ci-dessous lisent l'ordre final dans le DOM (post-drop)
    // puis appellent la méthode backend `reorder_*` qui valide le scope et
    // applique la nouvelle sequence (idx+1)*10. En cas d'erreur (cross-scope
    // par ex), on rollback en rechargeant le state depuis la DB.

    /**
     * v3.23-r4 : Calcule le nouvel ordre des IDs après un drop useSortable
     * (applyChangeOnDrop=false, DOM non muté). Le caller fournit la liste
     * des éléments triables — c'est lui qui choisit `:scope >` (sections, PGs)
     * vs descendants (lignes dont les <tr> sont imbriqués dans tbody).
     */
    _computeNewOrder(elements, dataAttr, draggedElement, previous, next) {
        const ids = elements
            .map((el) => parseInt(el.dataset[dataAttr], 10))
            .filter((n) => Number.isInteger(n));
        const draggedId = parseInt(draggedElement.dataset[dataAttr], 10);
        const filtered = ids.filter((id) => id !== draggedId);
        const neighborId = (n) =>
            n ? parseInt(n.dataset[dataAttr], 10) : null;
        const prevId = neighborId(previous);
        const nextId = neighborId(next);
        let insertAt;
        if (Number.isInteger(prevId)) {
            insertAt = filtered.indexOf(prevId) + 1;
        } else if (Number.isInteger(nextId)) {
            insertAt = filtered.indexOf(nextId);
        } else {
            insertAt = 0;
        }
        if (insertAt < 0) insertAt = filtered.length;
        filtered.splice(insertAt, 0, draggedId);
        return filtered;
    }

    async _onSectionDrop({ element, group, previous, next }) {
        const sectionId = parseInt(element.dataset.sectionId, 10);
        if (!Number.isInteger(sectionId) || !group) return;
        const parentRaw = group.dataset.sectionGroup;
        const parentId = parentRaw === "root" ? false : parseInt(parentRaw, 10) || false;
        const els = [...group.querySelectorAll(":scope > .o_engine_sortable_section")];
        const ordered = this._computeNewOrder(
            els, "sectionId", element, previous, next,
        );
        await this._withSaving(async () => {
            try {
                await this.orm.call(
                    "engine.control.template.section",
                    "reorder_sections",
                    [[], parentId, ordered],
                );
                await this.reload();
            } catch (err) {
                await this.reload();
                throw err;
            }
        });
    }

    async _onPGDrop({ element, group, previous, next }) {
        const pgId = parseInt(element.dataset.pgId, 10);
        if (!Number.isInteger(pgId) || !group) return;
        const sectionId = parseInt(group.dataset.pgGroup, 10);
        if (!Number.isInteger(sectionId)) return;
        const els = [...group.querySelectorAll(":scope > .o_engine_sortable_pg")];
        const ordered = this._computeNewOrder(
            els, "pgId", element, previous, next,
        );
        await this._withSaving(async () => {
            try {
                await this.orm.call(
                    "engine.control.template.product_group",
                    "reorder_pgs",
                    [[], sectionId, ordered],
                );
                await this.reload();
            } catch (err) {
                await this.reload();
                throw err;
            }
        });
    }

    async _onLineDrop({ element, group, previous, next }) {
        // v3.23-r4 : group = div.o_engine_pg_wrapper. Drag scope = produit
        // entier (lignes cross-tbody). La ligne déplacée prend le
        // subsection_id de son voisin (= tbody de la position de drop), ou
        // garde le sien si pas de voisin (drop en début/fin de PG vide).
        const lineId = parseInt(element.dataset.lineId, 10);
        if (!Number.isInteger(lineId) || !group) return;
        const pgId = parseInt(group.dataset.pgId, 10);
        if (!Number.isInteger(pgId)) return;
        // Snapshot subsection_id par ligne depuis le DOM courant (pré-drop,
        // applyChangeOnDrop=false donc le DOM reflète encore l'état d'origine).
        const rows = [...group.querySelectorAll(".o_engine_sortable_row")];
        const subByLine = new Map();
        for (const tr of rows) {
            const lid = parseInt(tr.dataset.lineId, 10);
            const tbody = tr.closest("tbody[data-sub-group]");
            const sid = tbody ? parseInt(tbody.dataset.subGroup, 10) : NaN;
            if (Number.isInteger(lid) && Number.isInteger(sid)) {
                subByLine.set(lid, sid);
            }
        }
        const neighborSub = (neighbor) => {
            const nid = neighbor && parseInt(neighbor.dataset.lineId, 10);
            return Number.isInteger(nid) ? subByLine.get(nid) : undefined;
        };
        const destSubId = neighborSub(previous)
            ?? neighborSub(next)
            ?? subByLine.get(lineId);
        const lineIds = this._computeNewOrder(
            rows, "lineId", element, previous, next,
        );
        const ordered = lineIds.map((lid) => ({
            line_id: lid,
            subsection_id: lid === lineId ? destSubId : subByLine.get(lid),
        })).filter((e) => Number.isInteger(e.subsection_id));
        if (!ordered.length) return;
        await this._withSaving(async () => {
            try {
                await this.orm.call(
                    "engine.control.template.line",
                    "reorder_lines_in_pg",
                    [[], pgId, ordered],
                );
                await this.reload();
            } catch (err) {
                await this.reload();
                throw err;
            }
        });
    }

    async addLine(subsectionId, currentCount) {
        await this._withSaving(async () => {
            const seq = (currentCount + 1) * 10;
            // v3.23-q23 : input_type est porté par la ligne. On lit le type
            // de la subsection pour set le default sur la nouvelle ligne
            // (sinon "measure" par défaut, ce qui ferait apparaître la
            // ligne comme mesure dans une subsection selection).
            const [sub] = await this.orm.read(
                "engine.control.template.subsection",
                [subsectionId],
                ["input_type"],
            );
            const inputType = (sub && sub.input_type) || "measure";
            const lineIds = await this.orm.create(
                "engine.control.template.line", [{
                    subsection_id: subsectionId,
                    name: _t("Nouvelle ligne"),
                    input_type: inputType,
                    sequence: seq,
                    // v3.24-t : default required_min=1.
                    required_min: 1,
                }],
            );
            const newLineId = lineIds[0];
            if (inputType === "selection" && newLineId) {
                await this.orm.create("engine.control.template.option", [
                    { line_id: newLineId, name: _t("Conforme"),
                      verdict_mapping: "keep", sequence: 10 },
                    { line_id: newLineId, name: _t("Réparer"),
                      verdict_mapping: "repair", sequence: 20 },
                    { line_id: newLineId, name: _t("Remplacer"),
                      verdict_mapping: "replace", sequence: 30 },
                ]);
            }
            await this.reload();
        });
    }

    async deleteLine(id) {
        await this._withSaving(async () => {
            await this._snapshotBeforeDelete("engine.control.template.line", id);
            const ok = await this._cleanupBlockingSessions([id]);
            if (!ok) return;
            await this.orm.unlink("engine.control.template.line", [id]);
            await this.reload();
        });
    }

    async updateLine(id, field, value) {
        await this._withSaving(async () => {
            await this.orm.write(
                "engine.control.template.line", [id], { [field]: value },
            );
            // v3.23-p : optimistic local update via 4 niveaux
            const walkSections = (sections) => {
                for (const section of sections) {
                    for (const pg of (section.product_groups || [])) {
                        for (const sub of (pg.subsections || [])) {
                            const line = (sub.lines || []).find((l) => l.id === id);
                            if (line) {
                                line[field] = value;
                                return true;
                            }
                        }
                    }
                    if (walkSections(section.children || [])) return true;
                }
                return false;
            };
            walkSections(this.state.sections);
            return;
        });
    }

    // ─── Event handlers (event → save) ─────────────────────────────────
    onSectionNameBlur(section, ev) {
        const val = ev.target.value.trim();
        if (val !== section.name) {
            this.updateSection(section.id, "name", val);
        }
    }

    // v3.23-q38 : qty BOM d'un PG (lue dans state.bomQtyByProduct, ou 1 si pas en BOM)
    getBomQtyForPG(pg) {
        const pid = pg.product_id ? pg.product_id[0] : null;
        if (!pid) return 1;
        const qty = (this.state.bomQtyByProduct || {})[pid];
        return Math.max(1, Math.round(qty || 1));
    }

    // v3.23-q38 : toggle "Pièces séparées" — appelle backend set_separate_parts
    // qui auto-configure positions_count = qty BOM sur toutes les subsections.
    async onTogglePgSeparateParts(pg, ev) {
        const newVal = ev.target.checked;
        if (pg.positions_are_separate_parts === newVal) return;
        await this._withSaving(async () => {
            this._pushUndo({
                type: "update",
                label: _t("Toggle pièces séparées"),
                model: "engine.control.template.product_group",
                recordId: pg.id,
                field: "positions_are_separate_parts",
                oldValue: pg.positions_are_separate_parts,
            });
            await this.orm.call(
                "engine.control.template.product_group",
                "set_separate_parts",
                [[pg.id], newVal],
            );
            await this.reload();
        });
    }

    // v19.0.31.0.58 : onTogglePgCompactPieces DROPÉ avec le field
    // compact_pieces_on_single_row (mode compact toujours actif).

    onProductGroupChange(pg, field, ev) {
        let val;
        if (field === "is_catchall" || field === "positions_are_separate_parts") {
            val = ev.target.checked;
        } else if (field === "product_id" || field === "rectif_control_type_id") {
            val = ev.target.value ? parseInt(ev.target.value, 10) : false;
        } else {
            val = ev.target.value;
        }
        const current = field === "product_id" || field === "rectif_control_type_id"
            ? (pg[field] ? pg[field][0] : false)
            : pg[field];
        if (current !== val) {
            this.updateProductGroup(pg.id, field, val);
        }
    }

    // v3.23-p : combo dropdown avec recherche intégrée pour product_id +
    // rectif_control_type_id sur product_group. Pattern : input qui sert à la
    // fois d'affichage de la sélection ET de filter quand le combo est ouvert.
    // v3.24-n (2026-05-15) : rectif_operation_id renommé en rectif_control_type_id.
    _comboKey(pg, field) {
        return `pg-${pg.id}-${field}`;
    }

    isComboOpen(pg, field) {
        return this.state.openCombo === this._comboKey(pg, field);
    }

    openComboBox(pg, field) {
        this.state.openCombo = this._comboKey(pg, field);
        this.state.comboSearch = "";
    }

    closeComboBox() {
        // Délai pour permettre le click sur une option (qui fire mousedown
        // avant le blur de l'input).
        setTimeout(() => {
            this.state.openCombo = null;
            this.state.comboSearch = "";
        }, 200);
    }

    onComboBoxInput(ev) {
        this.state.comboSearch = ev.target.value || "";
    }

    getFilteredOptions(field, pg) {
        // v19.0.29.0.32 (2026-05-19) — DROP du scope par section.source_bom_id.
        // Décision Augustin : le template affiche TOUTES les leaves de la
        // cascade explode (BOM à plat). Plus de filtrage par sub-BOM par
        // section. Si l'admin veut un scope restreint à une sub-BOM, il crée
        // un autre template avec bom_id pointant sur cette sub-BOM.
        const source = field === "product_id"
            ? this.state.bomProducts
            : this.state.controlTypes;
        const labelKey = field === "product_id" ? "display_name" : "name";
        const search = (this.state.comboSearch || "").toLowerCase().trim();
        if (!search) return source;
        return source.filter((o) =>
            ((o[labelKey] || "").toLowerCase().includes(search))
        );
    }

    pickComboBoxOption(pg, field, opt) {
        this.state.openCombo = null;
        this.state.comboSearch = "";
        const currentId = pg[field] ? pg[field][0] : false;
        if (currentId !== opt.id) {
            this.updateProductGroup(pg.id, field, opt.id);
        }
    }

    clearComboBox(pg, field) {
        this.state.openCombo = null;
        this.state.comboSearch = "";
        if (pg[field]) {
            this.updateProductGroup(pg.id, field, false);
        }
    }

    onSubsectionChange(sub, field, ev) {
        let val = ev.target.value;
        if (field === "positions_count_fixed") {
            val = parseInt(val, 10) || 1;
        }
        if (sub[field] !== val) {
            this.updateSubsection(sub.id, field, val);
        }
    }

    onSubsectionNameBlur(sub, ev) {
        this.onSubsectionChange(sub, "name", ev);
    }

    // v19.0.38.185.0 : changer le nombre de points de saisie ("Pts") d'UNE
    // SEULE ligne, sans toucher aux lignes voisines. Avant, le compte était
    // stocké sur le sous-tableau (positions_count_fixed) partagé par toutes
    // les lignes du même type → éditer le « Pts » d'une ligne déplaçait celui
    // des voisines. Désormais on écrit l'override `positions_count` sur la
    // ligne (0 = hérite, >=1 = propre à la ligne).
    async onChangeLinePositions(line, ev) {
        const newCount = parseInt(ev.target.value, 10);
        if (!newCount || newCount < 1) return;
        if (newCount === line.position_count) return;
        await this._withSaving(async () => {
            await this.orm.write(
                "engine.control.template.line",
                [line.id], { positions_count: newCount },
            );
            await this.reload();
        });
    }

    // v3.23-q11 : changer input_type d'une ligne existante (déplace vers
    // une autre subsection du même PG avec le nouveau type)
    async onChangeLineInputType(line, ev) {
        const newType = ev.target.value;
        await this._withSaving(async () => {
            await this.orm.call(
                "engine.control.template.line",
                "change_input_type",
                [[line.id], newType],
            );
            await this.reload();
        });
    }

    onLineChange(line, field, ev) {
        let val = ev.target.value;
        if (["tolerance_keep_min", "tolerance_keep_max",
             "tolerance_repair_min", "tolerance_repair_max",
             "tolerance_nominal"].includes(field)) {
            val = parseFloat(val) || 0.0;
        }
        if (line[field] !== val) {
            this.updateLine(line.id, field, val);
        }
    }

    // v3.24-t (2026-05-15) : remplace toggle "Requis" Boolean par input "Min"
    // (required_min Integer). Deux entry-points :
    //   - onToggleLineRequired : checkbox 0/1 → required_min = 0 ou
    //     position_count (nb de points effectif de la ligne).
    //   - onChangeLineRequiredMin : input number (ligne multi-points) →
    //     écrit la valeur Integer choisie (clamp [0..position_count]).
    // v19.0.38.185.0 : la borne vient désormais de line.position_count
    // (effectif PAR LIGNE), plus du sous-tableau → _findSubsectionForLine
    // supprimé (n'était utilisé que pour lire sub.position_count).
    async onToggleLineRequired(line, ev) {
        // v19.0.38.185.0 : borne = nb de points EFFECTIF de la ligne (override).
        const posCount = Math.max(1, line.position_count || 1);
        const newMin = ev.target.checked ? posCount : 0;
        const oldMin = line.required_min || 0;
        if (oldMin === newMin) return;
        await this._withSaving(async () => {
            this._pushUndo({
                type: "update",
                label: _t("Toggle Requis : ") + (line.name || _t("(sans nom)")),
                model: "engine.control.template.line",
                recordId: line.id,
                field: "required_min",
                oldValue: oldMin,
            });
            await this.orm.write(
                "engine.control.template.line", [line.id],
                { required_min: newMin },
            );
            line.required_min = newMin;
        });
    }

    async onChangeLineRequiredMin(line, ev) {
        // v19.0.38.185.0 : borne = nb de points EFFECTIF de la ligne (override).
        const posCount = Math.max(1, line.position_count || 1);
        let newVal = parseInt(ev.target.value, 10);
        if (isNaN(newVal) || newVal < 0) newVal = 0;
        if (newVal > posCount) newVal = posCount;
        const oldVal = line.required_min || 0;
        if (oldVal === newVal) return;
        await this._withSaving(async () => {
            this._pushUndo({
                type: "update",
                label: _t("Min positions requises : ") + (line.name || _t("(sans nom)")),
                model: "engine.control.template.line",
                recordId: line.id,
                field: "required_min",
                oldValue: oldVal,
            });
            await this.orm.write(
                "engine.control.template.line", [line.id],
                { required_min: newVal },
            );
            line.required_min = newVal;
        });
    }

    getRectifOperationName(rectifOpField) {
        if (!rectifOpField) return "";
        return rectifOpField[1] || "";
    }
}


registry.category("view_widgets").add(
    "engine_control_template_structure",
    {
        component: EngineControlTemplateStructure,
        extractProps: ({ attrs }) => ({}),
    },
);
