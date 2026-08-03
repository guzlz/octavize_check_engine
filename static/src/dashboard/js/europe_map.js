/** @odoo-module **/
// v19.0.38.118.0 — Carte choroplèthe Europe des ventes (BI).
//
// Réutilise EXACTEMENT le Leaflet déjà fourni par le module natif `web_map`
// (chargé à la demande via loadJS/loadCSS, comme le fait map_controller.js du
// natif), MAIS sans couche de tuiles : on rend uniquement les polygones pays
// d'un GeoJSON Europe, colorés selon l'intensité des ventes. Donc « une carte
// avec des couleurs et des infos », pas une vue type Google Maps.
//
// GeoJSON Europe (49 pays, propriétés iso2/name) embarqué dans le module et
// servi en statique (pas bundlé) — fetch à la demande quand l'onglet s'ouvre.

import { useService } from "@web/core/utils/hooks";
import { loadJS, loadCSS } from "@web/core/assets";
import { Component, onWillStart, onMounted, onWillUnmount, useRef, useState } from "@odoo/owl";

const GEOJSON_URL = "/octavize_check_engine/static/src/dashboard/data/europe.geojson";
const LEAFLET_JS = "/web_map/static/lib/leaflet/leaflet.js";
const LEAFLET_CSS = "/web_map/static/lib/leaflet/leaflet.css";

class DashboardEuropeMap extends Component {
    static template = "octavize_check_engine.DashboardEuropeMap";
    static props = { "*": true };

    setup() {
        this.orm = useService("orm");
        this.action = useService("action");
        this.mapRef = useRef("map");
        this.state = useState({ loading: true, error: null, data: null });
        this._leafletMap = null;
        this._geojson = null;

        onWillStart(async () => {
            try {
                await Promise.all([loadJS(LEAFLET_JS), loadCSS(LEAFLET_CSS)]);
                const [geo, payload] = await Promise.all([
                    fetch(GEOJSON_URL).then((r) => r.json()),
                    this.orm.call("engine.dashboard", "get_sales_geo_payload", ["all"]),
                ]);
                this._geojson = geo;
                this.state.data = payload;
            } catch (e) {
                this.state.error = "Carte indisponible";
            } finally {
                this.state.loading = false;
            }
        });

        onMounted(() => this._renderMap());
        onWillUnmount(() => {
            if (this._leafletMap) {
                this._leafletMap.remove();
                this._leafletMap = null;
            }
        });
    }

    get countries() {
        return (this.state.data && this.state.data.countries) || [];
    }

    get countriesByIso() {
        const m = {};
        for (const c of this.countries) {
            m[c.iso2] = c;
        }
        return m;
    }

    fmtMoney(v) {
        const n = Number(v || 0);
        try {
            return new Intl.NumberFormat("fr-FR", {
                style: "currency", currency: "EUR", maximumFractionDigits: 0,
            }).format(n);
        } catch (e) {
            return Math.round(n) + " €";
        }
    }

    // Dégradé : gris clair (0 vente) → orange marque (max). t = part du max.
    _colorFor(count, max) {
        if (!count) {
            return "#e9ecef";
        }
        const t = max > 0 ? count / max : 0;
        const a = 0.22 + 0.73 * t;
        return `rgba(245, 130, 32, ${a.toFixed(3)})`;
    }

    _renderMap() {
        if (!this.mapRef.el || !this._geojson || typeof L === "undefined") {
            return;
        }
        const data = this.state.data || {};
        const byIso = this.countriesByIso;
        const max = data.max_count || 0;
        const self = this;

        const map = L.map(this.mapRef.el, {
            zoomControl: true,
            scrollWheelZoom: false,
            attributionControl: false,
            dragging: true,
            minZoom: 2,
            maxZoom: 7,
        });
        this._leafletMap = map;
        // Fond neutre (pas de tuiles) : la couleur du conteneur est gérée en SCSS.

        const layer = L.geoJSON(this._geojson, {
            style(feature) {
                const iso = (feature.properties.iso2 || "").toUpperCase();
                const c = byIso[iso];
                return {
                    fillColor: self._colorFor(c ? c.count : 0, max),
                    fillOpacity: 1,
                    color: "#ffffff",
                    weight: 1,
                };
            },
            onEachFeature(feature, lyr) {
                const iso = (feature.properties.iso2 || "").toUpperCase();
                const c = byIso[iso];
                const name = feature.properties.name || iso;
                const count = c ? c.count : 0;
                const ca = c ? c.ca : 0;
                lyr.bindTooltip(
                    `<strong>${name}</strong><br/>${count} vente(s)<br/>${self.fmtMoney(ca)}`,
                    { sticky: true }
                );
                lyr.on({
                    mouseover() {
                        lyr.setStyle({ weight: 2, color: "#f58220" });
                        lyr.bringToFront();
                    },
                    mouseout() {
                        layer.resetStyle(lyr);
                    },
                    click() {
                        if (count) {
                            self._openCountry(iso, name);
                        }
                    },
                });
            },
        }).addTo(map);

        // Leaflet a besoin que le conteneur ait sa taille finale : on
        // recadre sur l'Europe au tick suivant (invalidateSize d'abord).
        setTimeout(() => {
            if (!this._leafletMap) {
                return;
            }
            map.invalidateSize();
            try {
                map.fitBounds(layer.getBounds(), { padding: [8, 8] });
            } catch (e) {
                map.setView([54, 15], 3);
            }
        }, 0);
    }

    async _openCountry(iso, name) {
        await this.action.doAction({
            type: "ir.actions.act_window",
            name: "Commandes — " + name,
            res_model: "sale.order",
            views: [[false, "list"], [false, "form"]],
            domain: [["state", "in", ["sale", "done"]], ["partner_id.country_id.code", "=", iso]],
            target: "current",
        });
    }
}

export { DashboardEuropeMap };
