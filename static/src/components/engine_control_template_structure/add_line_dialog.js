/** @odoo-module **/
/**
 * v3.23-q3 : mini-modal OWL pour ajouter un contrôle sur un produit BOM.
 * Remplace le window.prompt() basique.
 *
 * v3.24-p (2026-05-15) : prop `verdictOnLines` pour adapter l'UI selon le
 * type de contrôle. Si `verdictOnLines=false` (rectif Bloc/Culasse/Vilo,
 * CQ post sablage, CQ Final, Garantie) : pas de sélecteur produit, pas de
 * sélecteur Type rectif, pas d'option "selection" (keep/repair/replace),
 * default input_type = "boolean".
 */
import { Component, useState } from "@odoo/owl";
import { Dialog } from "@web/core/dialog/dialog";
import { _t } from "@web/core/l10n/translation";


const INPUT_TYPE_LABELS_FULL = {
    selection: "keep / repair / replace",
    measure: "Mesure de cote (mm, Nm...)",
    boolean: "GO / NO-GO",
    text: "Commentaire texte libre",
    photo: "Photo",
};


export class AddLineDialog extends Component {
    static template = "octavize_check_engine.AddLineDialog";
    static components = { Dialog };
    static props = {
        sectionId: Number,
        sectionName: String,
        bomProducts: Array,
        controlTypes: Array,
        defaultProductId: { type: [Number, Boolean], optional: true },
        defaultProductName: { type: String, optional: true },
        // v3.24-p : pilote l'affichage selon control_type.verdict_on_lines.
        verdictOnLines: { type: Boolean, optional: true },
        onConfirm: Function,
        close: Function,
    };
    static defaultProps = {
        verdictOnLines: true,
    };

    setup() {
        // v3.24-p : default input_type dépend de verdictOnLines.
        const defaultInputType = this.props.verdictOnLines ? "selection" : "boolean";
        // v3.24-t (2026-05-15) : default `required_min` (Integer) remplace
        // l'ancien Boolean `required`.
        // - verdict_on_lines=true (valorisation/diag) : 1 = au moins 1 saisie
        //   requise pour finaliser (case par défaut au max strict côté UI
        //   admin = nombre total de positions, mais ici ajout en single,
        //   donc 1 suffit).
        // - verdict_on_lines=false (rectif/CQ/garantie) : 0 = optionnel.
        const defaultRequiredMin = this.props.verdictOnLines ? 1 : 0;
        this.state = useState({
            product_id: this.props.verdictOnLines ? (this.props.defaultProductId || false) : false,
            product_display: this.props.verdictOnLines ? (this.props.defaultProductName || "") : "",
            name: "",
            input_type: defaultInputType,
            required_min: defaultRequiredMin,
            rectif_control_type_id: false,
            rectif_ct_display: "",
            tolerance_keep_min: "",
            tolerance_keep_max: "",
            tolerance_repair_min: "",
            tolerance_repair_max: "",
            tolerance_unit: "mm",
            unit: "",
            productSearch: "",
            ctSearch: "",
            showProductDropdown: false,
            showCtDropdown: false,
        });
    }

    // v3.24-p : labels filtrés (drop "selection" si verdict_on_lines=false).
    get INPUT_TYPE_LABELS() {
        if (this.props.verdictOnLines) {
            return INPUT_TYPE_LABELS_FULL;
        }
        const filtered = {};
        for (const k of Object.keys(INPUT_TYPE_LABELS_FULL)) {
            if (k === "selection") continue;
            filtered[k] = INPUT_TYPE_LABELS_FULL[k];
        }
        return filtered;
    }

    // v3.24-p : drives la visibilité des sélecteurs produit + type rectif.
    get showProductSelector() {
        return !!this.props.verdictOnLines;
    }
    get showRectifControlTypeSelector() {
        return !!this.props.verdictOnLines;
    }

    get filteredProducts() {
        const s = (this.state.productSearch || "").toLowerCase();
        if (!s) return this.props.bomProducts;
        return this.props.bomProducts.filter((p) =>
            (p.display_name || "").toLowerCase().includes(s)
        );
    }

    get filteredControlTypes() {
        const s = (this.state.ctSearch || "").toLowerCase();
        if (!s) return this.props.controlTypes;
        return this.props.controlTypes.filter((o) =>
            (o.name || "").toLowerCase().includes(s)
        );
    }

    openProductDropdown() {
        this.state.showProductDropdown = true;
        this.state.productSearch = "";
    }
    closeProductDropdown() {
        setTimeout(() => { this.state.showProductDropdown = false; }, 200);
    }
    pickProduct(product) {
        this.state.product_id = product ? product.id : false;
        this.state.product_display = product ? product.display_name : "";
        this.state.showProductDropdown = false;
    }
    onProductSearch(ev) {
        this.state.productSearch = ev.target.value;
    }

    openCtDropdown() {
        this.state.showCtDropdown = true;
        this.state.ctSearch = "";
    }
    closeCtDropdown() {
        setTimeout(() => { this.state.showCtDropdown = false; }, 200);
    }
    pickCt(op) {
        this.state.rectif_control_type_id = op ? op.id : false;
        this.state.rectif_ct_display = op ? op.name : "";
        this.state.showCtDropdown = false;
    }
    onCtSearch(ev) {
        this.state.ctSearch = ev.target.value;
    }

    onNameInput(ev) { this.state.name = ev.target.value; }
    onInputTypeChange(ev) { this.state.input_type = ev.target.value; }
    onUnitInput(ev) { this.state.unit = ev.target.value; }
    onTolMinKeep(ev) { this.state.tolerance_keep_min = ev.target.value; }
    onTolMaxKeep(ev) { this.state.tolerance_keep_max = ev.target.value; }
    onTolMinRepair(ev) { this.state.tolerance_repair_min = ev.target.value; }
    onTolMaxRepair(ev) { this.state.tolerance_repair_max = ev.target.value; }
    onTolUnit(ev) { this.state.tolerance_unit = ev.target.value; }
    // v3.24-t (2026-05-15) : input "Min positions requises" Integer (drop
    // toggle Boolean). 0 = optionnel, N>0 = au moins N positions à saisir.
    onRequiredMinChange(ev) {
        let v = parseInt(ev.target.value, 10);
        if (isNaN(v) || v < 0) v = 0;
        this.state.required_min = v;
    }

    onConfirmClick() {
        const name = (this.state.name || "").trim();
        if (!name) {
            this.state.name = "";
            return;
        }
        // v3.24-p : si verdict_on_lines=false, force product_id + rectif à
        // false (pas de rattachement produit/op rectif sur ces lignes).
        const productId = this.props.verdictOnLines
            ? (this.state.product_id || false) : false;
        const rectifCtId = this.props.verdictOnLines
            ? (this.state.rectif_control_type_id || false) : false;
        const vals = {
            name: name,
            input_type: this.state.input_type,
            product_id: productId,
            rectif_control_type_id: rectifCtId,
            // v3.24-t (2026-05-15) : payload `required_min` Integer.
            required_min: parseInt(this.state.required_min, 10) || 0,
        };
        if (this.state.input_type === "measure") {
            vals.unit = this.state.unit || "";
            vals.tolerance_unit = this.state.tolerance_unit || "";
            const parseFloatSafe = (v) => v === "" ? null : (parseFloat(v) || 0);
            vals.tolerance_keep_min = parseFloatSafe(this.state.tolerance_keep_min);
            vals.tolerance_keep_max = parseFloatSafe(this.state.tolerance_keep_max);
            vals.tolerance_repair_min = parseFloatSafe(this.state.tolerance_repair_min);
            vals.tolerance_repair_max = parseFloatSafe(this.state.tolerance_repair_max);
        }
        this.props.onConfirm(vals);
        this.props.close();
    }

    onCancelClick() {
        this.props.close();
    }
}


export class AddMultiposDialog extends Component {
    static template = "octavize_check_engine.AddMultiposDialog";
    static components = { Dialog };
    static props = {
        sectionId: Number,
        sectionName: String,
        bomProducts: Array,
        controlTypes: Array,
        onConfirm: Function,
        close: Function,
    };

    setup() {
        this.state = useState({
            name: "Métrologie",
            positions_count: 6,
            position_label_template: "Cyl {n}",
            product_id: false,
            product_display: "",
            rectif_control_type_id: false,
            rectif_ct_display: "",
            productSearch: "",
            ctSearch: "",
            showProductDropdown: false,
            showCtDropdown: false,
        });
    }

    get filteredProducts() {
        const s = (this.state.productSearch || "").toLowerCase();
        if (!s) return this.props.bomProducts;
        return this.props.bomProducts.filter((p) =>
            (p.display_name || "").toLowerCase().includes(s)
        );
    }
    get filteredControlTypes() {
        const s = (this.state.ctSearch || "").toLowerCase();
        if (!s) return this.props.controlTypes;
        return this.props.controlTypes.filter((o) =>
            (o.name || "").toLowerCase().includes(s)
        );
    }

    openProductDropdown() {
        this.state.showProductDropdown = true; this.state.productSearch = "";
    }
    closeProductDropdown() {
        setTimeout(() => { this.state.showProductDropdown = false; }, 200);
    }
    pickProduct(product) {
        this.state.product_id = product ? product.id : false;
        this.state.product_display = product ? product.display_name : "";
        this.state.showProductDropdown = false;
    }
    onProductSearch(ev) { this.state.productSearch = ev.target.value; }

    openCtDropdown() {
        this.state.showCtDropdown = true; this.state.ctSearch = "";
    }
    closeCtDropdown() {
        setTimeout(() => { this.state.showCtDropdown = false; }, 200);
    }
    pickCt(op) {
        this.state.rectif_control_type_id = op ? op.id : false;
        this.state.rectif_ct_display = op ? op.name : "";
        this.state.showCtDropdown = false;
    }
    onCtSearch(ev) { this.state.ctSearch = ev.target.value; }

    onNameInput(ev) { this.state.name = ev.target.value; }
    onPositionsInput(ev) {
        this.state.positions_count = parseInt(ev.target.value, 10) || 1;
    }
    onLabelInput(ev) {
        this.state.position_label_template = ev.target.value;
    }

    onConfirmClick() {
        const name = (this.state.name || "").trim();
        if (!name) { return; }
        this.props.onConfirm({
            name: name,
            positions_count: this.state.positions_count,
            position_label_template: this.state.position_label_template || "Pos {n}",
            product_id: this.state.product_id || false,
            rectif_control_type_id: this.state.rectif_control_type_id || false,
        });
        this.props.close();
    }

    onCancelClick() { this.props.close(); }
}
