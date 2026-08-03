/** @odoo-module **/
// EmptyState — etat vide unifie. Affiche icon + message + CTA optionnel.

import { Component } from "@odoo/owl";

class EmptyState extends Component {
    static template = "octavize_check_engine.EmptyState";
    static props = {
        icon: { type: String, optional: true },
        title: { type: String, optional: true },
        message: { type: String, optional: true },
        ctaLabel: { type: String, optional: true },
        onCta: { type: Function, optional: true },
    };
    static defaultProps = {
        icon: "fa-inbox",
        title: "Aucun élément",
        message: "Rien à afficher pour le moment.",
    };
}

export { EmptyState };
