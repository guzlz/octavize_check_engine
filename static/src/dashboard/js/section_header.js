/** @odoo-module **/
// SectionHeader — titre de section uniforme avec count badge + actions.
//
// Props :
//   - title       : string (obligatoire)
//   - subtitle    : string (optionnel)
//   - icon        : fa-icon (optionnel)
//   - count       : number (optionnel, badge a cote du titre)
//   - tone        : "default"|"good"|"warning"|"danger"  -> couleur du badge

import { Component } from "@odoo/owl";

class SectionHeader extends Component {
    static template = "octavize_check_engine.SectionHeader";
    static props = {
        title: { type: String },
        subtitle: { type: String, optional: true },
        icon: { type: String, optional: true },
        count: { type: Number, optional: true },
        tone: { type: String, optional: true },
        slots: { type: Object, optional: true },
    };
    static defaultProps = {
        tone: "default",
    };

    get toneClass() {
        const t = this.props.tone || "default";
        return ["default", "good", "warning", "danger"].includes(t) ? t : "default";
    }
}

export { SectionHeader };
