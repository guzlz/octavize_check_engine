/** @odoo-module **/
// Carte dossier reutilisable.

import { Component, useState } from "@odoo/owl";
import { DashboardPiecesModal } from "./dashboard_pieces_modal";
import { UnreadDot } from "./unread_dot";

export class DashboardDossierCard extends Component {
    static template = "octavize_check_engine.DashboardDossierCard";
    static components = { DashboardPiecesModal, UnreadDot };
    static props = {
        dossier: Object,
        onClick: Function,
        onReports: Function,
    };

    setup() {
        this.state = useState({
            piecesModalOpen: false,
            piecesModalStatus: "to_order",
        });
    }

    get typeClass() {
        const t = (this.props.dossier && this.props.dossier.type_OF) || "";
        return "type-" + t.toLowerCase();
    }

    get slaColor() {
        const status = this.props.dossier && this.props.dossier.delai_status;
        if (status === "overdue") return "danger";
        if (status === "warning") return "warning";
        if (status === "on_track") return "success";
        return "muted";
    }

    // Garde slaLabel comme alias pour compat ascendante.
    get slaLabel() {
        return this.delaiLabel;
    }

    get delaiLabel() {
        const d = this.props.dossier || {};
        const remaining = d.delai_jours_restants;
        const status = d.delai_status || "on_track";
        if (remaining === null || remaining === undefined) return "—";
        if (status === "overdue") {
            return `SLA dépassé de ${Math.abs(remaining)}j`;
        }
        if (status === "warning") {
            return `${remaining}j (à surveiller)`;
        }
        return `${remaining}j restants`;
    }

    get daysAtStateLabel() {
        const d = this.props.dossier || {};
        const days = d.days_at_state || 0;
        return days > 0 ? `${days}j à cette étape` : "";
    }

    get priorityLabel() {
        const p = this.props.dossier && this.props.dossier.business_priority;
        if (!p) return "";
        const map = {
            maximale: "MAXIMALE",
            critique: "Temps critique",
            stock: "Stock",
            normale: "",
        };
        return map[p] || "";
    }

    get pieceStatus() {
        const d = this.props.dossier || {};
        return {
            to_order:  d.piece_to_order  || 0,
            to_repair: d.piece_to_repair || 0,
            ready:     d.piece_ready     || 0,
        };
    }

    get hasPieceInfo() {
        const ps = this.pieceStatus;
        return ps.to_order || ps.to_repair || ps.ready;
    }

    get coverageBadge() {
        const d = this.props.dossier || {};
        if (!d.warranty_coverage_label) return null;
        const map = {
            full:    "success",
            partial: "warning",
            none:    "danger",
            pending: "info",
        };
        return {
            label: d.warranty_coverage_label,
            color: map[d.warranty_coverage] || "muted",
        };
    }

    open() {
        this.props.onClick(this.props.dossier);
    }

    openReports(ev) {
        if (ev && ev.stopPropagation) ev.stopPropagation();
        this.props.onReports(this.props.dossier);
    }

    openPiecesModal(status, ev) {
        if (ev && ev.stopPropagation) ev.stopPropagation();
        this.state.piecesModalStatus = status;
        this.state.piecesModalOpen = true;
    }

    closePiecesModal() {
        this.state.piecesModalOpen = false;
    }
}
