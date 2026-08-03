/** @odoo-module **/
// ActionPill — bouton CTA standard pour declencher des actions depuis le
// dashboard. Utilise dans les cards dossier / WO / chariot / etc.
//
// Variantes (props.variant) :
//   - "primary"   : bouton principal (couleur metier)
//   - "secondary" : bouton secondaire (gris)
//   - "success"   : action positive
//   - "warning"   : action attentionnee
//   - "danger"    : action destructive (refus, annulation)
//   - "ghost"     : transparent avec bord, le moins visible
//
// Tailles (props.size) : "sm" | "md" | "lg" (default md)
//
// Affiche un spinner quand props.loading=true.

import { Component } from "@odoo/owl";

class ActionPill extends Component {
    static template = "octavize_check_engine.ActionPill";
    static props = {
        label: { type: String },
        icon: { type: String, optional: true },
        variant: { type: String, optional: true },
        size: { type: String, optional: true },
        onClick: { type: Function, optional: true },
        loading: { type: Boolean, optional: true },
        disabled: { type: Boolean, optional: true },
        title: { type: String, optional: true },
    };
    static defaultProps = {
        variant: "primary",
        size: "md",
        loading: false,
        disabled: false,
    };

    async onPillClick(ev) {
        ev.stopPropagation();
        if (this.props.disabled || this.props.loading) return;
        if (this.props.onClick) await this.props.onClick();
    }

    get variantClass() {
        const v = this.props.variant || "primary";
        return ["primary", "secondary", "success", "warning", "danger", "ghost"].includes(v) ? v : "primary";
    }

    get sizeClass() {
        const s = this.props.size || "md";
        return ["sm", "md", "lg"].includes(s) ? s : "md";
    }
}

export { ActionPill };
