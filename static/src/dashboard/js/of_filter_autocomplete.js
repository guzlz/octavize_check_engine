/** @odoo-module **/
// Augustin 2026-05-03 (S5) — Composant autocomplete sur OF (mrp.production).
//
// Utilisé dans sub_demontage / sub_usinage / sub_assemblage pour filtrer
// le contenu du sub-dashboard par OF (numéro / référence dossier).
//
// Props :
//   - selectedOf : { id, name, dossier_name, partner_name } | null
//   - onSelect(of) : callback appelé quand l'utilisateur sélectionne un OF
//   - onClear() : callback pour retirer le filtre
//
// UX : champ texte avec dropdown, debounce 250ms, RPC search_of(query).
// Tape "0058" → suggère "MAT/2026/M97.01/0058 — Client X".
// Bouton clear (×) si selectedOf, sinon icône loupe.
// Bouton "Recherche avancée" pour ouvrir la liste mrp.production complète.

import { useService } from "@web/core/utils/hooks";
import { Component, useState, useRef, onMounted, onWillUnmount } from "@odoo/owl";

const SEARCH_DEBOUNCE_MS = 250;

class OfFilterAutocomplete extends Component {
    static template = "octavize_check_engine.OfFilterAutocomplete";
    static props = {
        selectedOf: { type: [Object, { value: null }], optional: true },
        onSelect: { type: Function },
        onClear: { type: Function, optional: true },
        placeholder: { type: String, optional: true },
    };
    static defaultProps = {
        selectedOf: null,
        placeholder: "Rechercher (Ctrl+K)",
    };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.state = useState({
            query: "",
            results: [],
            open: false,
            loading: false,
            highlightIndex: -1,
        });
        this._debounceTimer = null;
        this.inputRef = useRef("inputRef");
        this._onDocClick = this._onDocClick.bind(this);
        this._onGlobalKeyDown = this._onGlobalKeyDown.bind(this);

        onMounted(() => {
            document.addEventListener("click", this._onDocClick);
            window.addEventListener("keydown", this._onGlobalKeyDown);
        });
        onWillUnmount(() => {
            document.removeEventListener("click", this._onDocClick);
            window.removeEventListener("keydown", this._onGlobalKeyDown);
            if (this._debounceTimer) clearTimeout(this._debounceTimer);
        });
    }

    // Augustin 2026-05-03 (S7) : Ctrl+K = focus champ recherche
    _onGlobalKeyDown(ev) {
        if ((ev.ctrlKey || ev.metaKey) && (ev.key === "k" || ev.key === "K")) {
            ev.preventDefault();
            if (this.inputRef.el) {
                this.inputRef.el.focus();
                this.inputRef.el.select();
            } else if (this.props.selectedOf && this.props.onClear) {
                // Si OF déjà sélectionné, clear pour libérer le champ
                this.props.onClear();
            }
        }
    }

    _onDocClick(ev) {
        // Ferme le dropdown si click hors composant
        const root = this.inputRef.el && this.inputRef.el.closest(".grev-of-filter");
        if (root && !root.contains(ev.target)) {
            this.state.open = false;
        }
    }

    onInput(ev) {
        this.state.query = ev.target.value || "";
        this.state.highlightIndex = -1;
        if (this._debounceTimer) clearTimeout(this._debounceTimer);
        if (!this.state.query.trim()) {
            this.state.results = [];
            this.state.open = false;
            return;
        }
        this.state.open = true;
        this.state.loading = true;
        this._debounceTimer = setTimeout(() => this._search(), SEARCH_DEBOUNCE_MS);
    }

    onFocus() {
        if (this.state.results.length > 0) {
            this.state.open = true;
        }
    }

    async _search() {
        const q = this.state.query.trim();
        if (!q) {
            this.state.results = [];
            this.state.loading = false;
            return;
        }
        try {
            const results = await this.orm.call(
                "engine.dashboard", "search_of", [q],
            );
            this.state.results = results || [];
        } catch (e) {
            this.state.results = [];
        } finally {
            this.state.loading = false;
        }
    }

    onSelect(of) {
        this.props.onSelect(of);
        this.state.query = "";
        this.state.results = [];
        this.state.open = false;
    }

    onClear() {
        if (this.props.onClear) this.props.onClear();
        this.state.query = "";
        this.state.results = [];
        this.state.open = false;
    }

    onKeyDown(ev) {
        if (!this.state.open || !this.state.results.length) return;
        if (ev.key === "ArrowDown") {
            ev.preventDefault();
            this.state.highlightIndex = Math.min(
                this.state.highlightIndex + 1,
                this.state.results.length - 1,
            );
        } else if (ev.key === "ArrowUp") {
            ev.preventDefault();
            this.state.highlightIndex = Math.max(this.state.highlightIndex - 1, 0);
        } else if (ev.key === "Enter") {
            ev.preventDefault();
            const idx = this.state.highlightIndex >= 0
                ? this.state.highlightIndex
                : 0;
            const of = this.state.results[idx];
            if (of) this.onSelect(of);
        } else if (ev.key === "Escape") {
            this.state.open = false;
        }
    }

    async openAdvancedSearch() {
        // Ouvre la liste complète mrp.production filtrée sur les OF moteur
        // actifs. Augustin 2026-05-03 (fix 13.73) : doAction OWL exige
        // `views` (array de tuples), pas `view_mode` (string).
        await this.action.doAction({
            type: "ir.actions.act_window",
            name: "Recherche avancée OF moteur",
            res_model: "engine.refurbish.order",
            views: [[false, "list"], [false, "form"]],
            view_mode: "list,form",
            domain: [["lot_id", "!=", false]],
            context: {},
            target: "current",
        });
    }
}

export { OfFilterAutocomplete };
