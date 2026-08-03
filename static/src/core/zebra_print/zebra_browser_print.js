/** @odoo-module **/
// v19.0.38.281.0 (Augustin) — Impression ZPL directe via Zebra Browser Print.
//
// L'étiquette sous-ensemble est rendue en ZPL natif (rapport qweb-text, cf
// reports/engine_subassembly_label_zebra_report.xml). L'action serveur
// action_print_lot_labels retourne une action client 'engine_zebra_print' avec
// { zpl, filename, label_count }. Ici on envoie le ZPL à l'imprimante par défaut
// de Browser Print (déjà installé + joignable sur le poste atelier :
// https://127.0.0.1:9101/default?type=printer répond le JSON de l'imprimante).
//
// Protocole REST vérifié dans la lib officielle BrowserPrint 3.0.216 :
//   - base = http://127.0.0.1:9100/  ; en page HTTPS => https://127.0.0.1:9101/
//   - GET  {base}default?type=printer  -> device par défaut (JSON)
//   - POST {base}write  body {device, data}  -> impression brute
// ⚠ XHR brut SANS header custom : la lib ne pose AUCUN setRequestHeader, donc la
// requête reste « simple » (Content-Type text/plain par défaut) et ÉVITE le
// preflight CORS OPTIONS que Browser Print ne gère pas. Mettre application/json
// ferait échouer l'appel.
//
// Si Browser Print est injoignable (service coupé / certificat 127.0.0.1:9101 non
// accepté), on prévient + on télécharge le .zpl en secours (jamais bloqué).

import { registry } from "@web/core/registry";

/** Base URL Browser Print selon le protocole de la page (cf lib officielle). */
function browserPrintBase() {
    return location.protocol === "https:"
        ? "https://127.0.0.1:9101/"
        : "http://127.0.0.1:9100/";
}

/** Télécharge le ZPL en .zpl (secours quand Browser Print n'est pas joignable). */
function downloadZpl(zpl, filename) {
    const blob = new Blob([zpl], { type: "text/plain;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename || "etiquettes.zpl";
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(url);
}

/**
 * XHR brut SANS aucun header personnalisé — reproduit exactement BrowserPrint.js
 * (aucun setRequestHeader => requête « simple », pas de preflight CORS).
 */
function bpRequest(method, url, body) {
    return new Promise((resolve, reject) => {
        const xhr = new XMLHttpRequest();
        xhr.open(method, url, true);
        xhr.onreadystatechange = () => {
            if (xhr.readyState !== XMLHttpRequest.DONE) {
                return;
            }
            if (xhr.status === 200) {
                resolve(xhr.responseText);
            } else {
                reject(new Error(`${method} ${url} -> HTTP ${xhr.status || "0 (réseau/cert)"}`));
            }
        };
        xhr.onerror = () =>
            reject(new Error(`${method} ${url} -> échec réseau (cert 127.0.0.1:9101 non accepté ?)`));
        xhr.send(body);
    });
}

/**
 * Récupère l'imprimante par défaut puis lui envoie le ZPL brut.
 * Si la vraie lib window.BrowserPrint est exposée par l'app du poste, on
 * l'utilise (chemin officiel) ; sinon on refait son REST à l'identique.
 */
async function sendViaBrowserPrint(zpl) {
    // Chemin 1 — lib officielle si présente globalement.
    if (window.BrowserPrint && typeof window.BrowserPrint.getDefaultDevice === "function") {
        return new Promise((resolve, reject) => {
            window.BrowserPrint.getDefaultDevice(
                "printer",
                (device) => {
                    if (!device) {
                        reject(new Error("Aucune imprimante par défaut (BrowserPrint)."));
                        return;
                    }
                    device.send(
                        zpl,
                        () => resolve(device),
                        (err) => reject(new Error("BrowserPrint send: " + err))
                    );
                },
                (err) => reject(new Error("BrowserPrint getDefaultDevice: " + err))
            );
        });
    }
    // Chemin 2 — REST identique à la lib (XHR brut, pas de header custom).
    const base = browserPrintBase();
    const defText = await bpRequest("GET", `${base}default?type=printer`);
    const device = JSON.parse(defText);
    if (!device || !device.uid) {
        throw new Error("Aucune imprimante par défaut dans Browser Print.");
    }
    await bpRequest("POST", `${base}write`, JSON.stringify({ device, data: zpl }));
    return device;
}

/**
 * Action client déclenchée par le bouton OF « Étiquettes pièces ».
 * params : { zpl: string, filename: string, label_count: number }
 */
async function engineZebraPrint(env, action) {
    const notification = env.services.notification;
    const params = (action && action.params) || {};
    const zpl = params.zpl || "";
    const filename = params.filename || "etiquettes.zpl";
    const count = params.label_count || 0;

    if (!zpl) {
        notification.add("Aucune étiquette à imprimer.", { type: "warning" });
        return;
    }

    try {
        const device = await sendViaBrowserPrint(zpl);
        const printerName = (device && device.name) || "Zebra";
        notification.add(
            `${count} étiquette(s) envoyée(s) à l'imprimante ${printerName}.`,
            { type: "success" }
        );
    } catch (err) {
        console.warn("[engine_zebra_print] Browser Print indisponible:", err);
        const certUrl =
            location.protocol === "https:"
                ? "https://127.0.0.1:9101"
                : "http://127.0.0.1:9100";
        notification.add(
            "Impression directe Zebra indisponible (Browser Print non joignable " +
            "ou certificat non accepté sur ce poste). " +
            "Le fichier ZPL a été téléchargé en secours. " +
            "Pour l'impression en un clic : ouvrez une fois " +
            certUrl +
            "/default?type=printer (cette adresse EXACTE) et acceptez le certificat, " +
            "puis réessayez.",
            { type: "warning", sticky: true }
        );
        downloadZpl(zpl, filename);
    }
}

registry.category("actions").add("engine_zebra_print", engineZebraPrint);

export { sendViaBrowserPrint, downloadZpl };
