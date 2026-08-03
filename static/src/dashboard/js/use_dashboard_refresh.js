/** @odoo-module **/
// Augustin 2026-05-03 (S2bis) : hook reutilisable pour ecouter l'event
// global de refresh declenche par le bouton de la sidebar primaire.
//
// Usage dans un sub-dashboard :
//   import { useDashboardRefresh } from "./use_dashboard_refresh";
//   ...
//   setup() {
//       ...
//       useDashboardRefresh(() => this._fetch());
//   }

import { onMounted, onWillUnmount } from "@odoo/owl";

export const FLAT_REFRESH_EVENT = "flat.dashboard.refresh";

export function useDashboardRefresh(refreshFn) {
    const handler = () => {
        try { refreshFn(); } catch (e) { /* ignore */ }
    };
    onMounted(() => {
        window.addEventListener(FLAT_REFRESH_EVENT, handler);
    });
    onWillUnmount(() => {
        window.removeEventListener(FLAT_REFRESH_EVENT, handler);
    });
}
