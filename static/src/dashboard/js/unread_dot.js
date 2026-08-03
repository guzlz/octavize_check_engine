/** @odoo-module **/
// UnreadDot — pastille ponctuelle (1 dot rouge) sur une card individuelle.
//
// Augustin 2026-05-03 : pastilles sur elements (OF, dossiers, WO, chariots,
// lots) en plus des pastilles agregees sur scope/chip/primary. Sur l'element
// la pastille est binaire (1 dot, pas de chiffre) ; le compteur monte sur le
// chip parent = nombre d'elements non lus dans le scope.
//
// Usage :
//   <UnreadDot unread="card.unread"/>
//
// Pas de logique d'auto-mark ici : c'est le composant parent qui collecte
// les ids visibles et appelle `engine.dashboard.mark_elements_read` apres
// 1.5s d'affichage (cf. `useUnreadAutoMark` dans chaque sub_*).

import { Component } from "@odoo/owl";

class UnreadDot extends Component {
    static template = "octavize_check_engine.UnreadDot";
    static props = {
        unread: { type: Boolean, optional: true },
        title: { type: String, optional: true },
    };
    static defaultProps = {
        unread: false,
        title: "Nouveau / non lu",
    };
}

export { UnreadDot };
