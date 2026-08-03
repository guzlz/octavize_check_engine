/** @odoo-module **/
// StatCard — carte KPI uniforme pour tous les sous-dashboards.
//
// Props :
//   - icon       : string fa-icon (ex: "fa-cube")
//   - label      : string label affiche sous la valeur
//   - value      : string|number valeur affichee en gros
//   - hint       : string sous-titre optionnel
//   - signal     : "neutral"|"good"|"warning"|"danger" couleur du voyant
//   - clickable  : bool si true, card cliquable
//   - onClick    : Function callback au clic
//   - delta      : { value: string, direction: "up"|"down"|"flat" } trend optionnel

import { Component } from "@odoo/owl";

class StatCard extends Component {
    static template = "octavize_check_engine.StatCard";
    static props = {
        icon: { type: String, optional: true },
        label: { type: String },
        value: { type: [String, Number], optional: true },
        hint: { type: String, optional: true },
        signal: { type: String, optional: true },
        clickable: { type: Boolean, optional: true },
        onClick: { type: Function, optional: true },
        delta: { type: Object, optional: true },
    };
    static defaultProps = {
        icon: "fa-circle-o",
        signal: "neutral",
        clickable: false,
    };

    onCardClick() {
        if (this.props.clickable && this.props.onClick) {
            this.props.onClick();
        }
    }

    get displayValue() {
        const v = this.props.value;
        if (v === undefined || v === null || v === "") return "—";
        return v;
    }

    get signalClass() {
        const s = this.props.signal || "neutral";
        return ["neutral", "good", "warning", "danger"].includes(s) ? s : "neutral";
    }
}

export { StatCard };
