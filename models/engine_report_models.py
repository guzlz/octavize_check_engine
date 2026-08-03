"""Classes Python associées aux rapports QWeb du module engine_core.

v3.25-a (2026-05-15) : drop massif des 10 anciennes classes liées au QC
natif `quality.check` (RTD, Machining Head/Block, Assembly, QualityControl,
Usinage Bloc/Culasse/Vilebrequin, PreDiagnostic, ValorizationFinal). Toutes
ces classes avaient des sections CQ vides depuis v3.18.4 ("TODO engine.control."
jamais implémenté). Elles sont remplacées par UN seul rapport QWeb générique
sur `engine.control.session` qui boucle nativement sur la structure
section/subsection/line + tolérances snapshotées + photos.

Conservées (rapports métier non-CQ) :
  - ReportEngineWarranty : certificat garantie (texte légal)
  - ReportEngineUsinageDelivery : bordereau de livraison rectification
  - ReportEngineWarrantyIntervention : rapport intervention garantie

Ajouté :
  - ReportEngineControlSession : rapport QWeb générique pour les 6 contrôles
    qualité (Valorisation, CQ post sablage, Rectif Vilo/Culasse/Bloc, CQ Final).
"""
from odoo import api, models
from odoo.tools import format_date


# ---------------------------------------------------------------------------
# Engine Control Session — rapport CQ générique (6 types)
# ---------------------------------------------------------------------------

class ReportEngineControlSession(models.AbstractModel):
    """Rapport QWeb générique pour engine.control.session.

    Couvre tous les types de contrôle qualité (verdict_on_lines ou pas).
    Le template QWeb boucle directement sur le record session : sections,
    subsections, lines, mesures, photos, verdict global. Aucune logique
    Python custom — les related stores + computed fields de la session
    fournissent toutes les données affichées.
    """

    # _name raccourci pour rester sous la limite Postgres 63 chars sur le
    # nom de table auto-généré (`report_octavize_check_engine_<suffix>`).
    _name = 'report.octavize_check_engine.engine_cq_session_report'
    _description = 'Engine Control Session Report'

    @api.model
    def _get_report_values(self, docids, data=None):
        docs = self.env['engine.control.session'].browse(docids)
        return {
            'doc_ids': docids,
            'doc_model': 'engine.control.session',
            'docs': docs,
        }


# ---------------------------------------------------------------------------
# Bon de livraison Usinage (Plan 03 §1)
# ---------------------------------------------------------------------------

class ReportEngineUsinageDelivery(models.AbstractModel):
    """Bon de livraison rectification (modèle engine.dossier).

    Liste les pièces rectifiées (avec opérations) et les pièces retournées
    sans rectification (HS ou conservées). Aucune donnée CQ — pur métier.
    """

    _name = 'report.octavize_check_engine.engine_usinage_delivery'
    _description = 'Engine Usinage Delivery Note'

    @api.model
    def _get_report_values(self, docids, data=None):
        docs = self.env['engine.dossier'].browse(docids)

        dossier_data = {}
        for doc in docs:
            pieces = doc.piece_ids
            repaired_pieces = pieces.filtered(lambda p: p.state == 'repaired')
            # v19.0.37.33.0 : engine.dossier.piece n'a NI 'verdict' NI état
            # 'hs_returned' (états réels : expected/received/in_diagnosis/
            # quoted/in_progress/repaired/returned). Le filtre référençait des
            # champs DROPPÉS → le BL usinage plantait en 500. Les pièces rendues
            # sans rectif = état 'returned'.
            returned_pieces = pieces.filtered(lambda p: p.state == 'returned')
            dossier_data[doc.id] = {
                'motor': doc.lot_id,
                'all_pieces': pieces,
                'repaired_pieces': repaired_pieces.sorted('sequence'),
                'returned_pieces': returned_pieces.sorted('sequence'),
            }

        return {
            'doc_ids': docids,
            'doc_model': 'engine.dossier',
            'docs': docs,
            'dossier_data': dossier_data,
        }


# ---------------------------------------------------------------------------
# Certificat de garantie (Process Garantie)
# ---------------------------------------------------------------------------

class ReportEngineWarranty(models.AbstractModel):
    """Certificat de garantie moteur (modèle stock.lot).

    Texte légal + numéros de série des sous-ensembles assemblés (culasses B1/B2,
    short-bloc/carter, vilebrequin, IMS). v19.0.38.167.0 (LOT C1) — les buckets
    bloc/culasse/ims, vides depuis Sprint 14 (drop engine.checklist.line), sont
    RECONNECTÉS sur les sous-ensembles sériés réellement produits :

      - culasses assemblées (386/387, engine_rectif_mode='culasse') : produites
        par les SOUS-OF de rectification (child_refurbish_order_ids du carrier)
        via engine.stock.flow.reassemble_subassembly ;
      - short-bloc / carter (983) : produit TARD par le carrier lui-même
        (reassemble_subassembly côté carrier, engine_rectif_mode=False) ;
      - vilebrequin / IMS sériés s'il y en a, par catégorie produit.

    Résolution = lots portés par les MOVES DE PRODUCTION (src=production, produit
    ≠ moteur, état done) du carrier ET de ses sous-OF. C'est la source la plus
    fiable : un move de production stocke le lot série produit, et l'estampille
    engine_refurbish_order_id (cf decompose/reassemble_subassembly). On ne se
    repose PAS sur engine_dossier_id des lots, que le DÉCOMPOSE pose aussi sur
    les cores BRUTS (culasse nue, vilo core…) — non assemblés, à exclure.

    Le rapport est en LECTURE SEULE : toute résolution ambiguë ou vide retombe
    proprement sur des buckets vides (pas de crash).
    """

    _name = 'report.octavize_check_engine.engine_warranty_report'
    _description = 'Engine Warranty Certificate'

    def _engine_warranty_bucket_for(self, product):
        """Classe un produit sous-ensemble dans un bucket certificat.

        Priorité : engine_rectif_mode (le plus précis) puis catégorie produit.
        IMS testé AVANT bloc car category_engine_ims est un ENFANT de
        category_engine_block (le short-bloc/carter retomberait sinon dans bloc
        à tort, ou inversement). Retourne 'culasse' | 'bloc' | 'vilo' | 'ims' |
        None (None = pièce non classable → ignorée du certificat).
        """
        tmpl = product.product_tmpl_id
        mode = tmpl.engine_rectif_mode
        if mode == 'culasse':
            return 'culasse'
        if mode == 'vilebrequin':
            return 'vilo'
        if mode == 'bloc':
            return 'bloc'
        # Pas de mode (ex. short-bloc 983) → catégorie. IMS d'abord (sous-cat
        # de bloc), puis vilo (sous-cat de bloc), puis bloc, puis culasse.
        ref = self.env.ref
        cats = {
            'ims': ref('octavize_check_engine.category_engine_ims',
                       raise_if_not_found=False),
            'vilo': ref('octavize_check_engine.category_engine_crankshaft',
                        raise_if_not_found=False),
            'bloc': ref('octavize_check_engine.category_engine_block',
                        raise_if_not_found=False),
            'culasse': ref('octavize_check_engine.category_engine_head',
                           raise_if_not_found=False),
        }
        # Ensemble des catégories ancêtres-ou-soi (remontée parent_id ; pas de
        # parent_path_ids() natif sur product.category en v19).
        ancestors = self.env['product.category']
        categ = product.categ_id
        while categ:
            ancestors |= categ
            categ = categ.parent_id
        for bucket in ('ims', 'vilo', 'bloc', 'culasse'):
            target = cats.get(bucket)
            if target and target in ancestors:
                return bucket
        return None

    def _engine_warranty_subassembly_lots(self, motor_lot):
        """Lots série des sous-ensembles assemblés produits pour ce moteur,
        regroupés par bucket {bloc/culasse/vilo/ims: stock.lot recordset}.

        Chemin : moteur (lot) → OF carrier le plus récent → (carrier + sous-OF)
        → moves de production (src=production, état done) → lots de leurs lignes,
        restreints aux SOUS-ENSEMBLES ASSEMBLÉS attendus.

        Discriminant ASSEMBLÉ vs BRUT (point d'ambiguïté à connaître) : le
        DÉCOMPOSE produit aussi des moves src=production pour les CORES BRUTS
        sériés (culasse nue 1582/1583, vilo core…) qui partagent la CATÉGORIE des
        assemblés (Culasses, Bloc…) → un filtre par catégorie seul les
        confondrait. On RESTREINT donc aux produits qui sont de vrais
        sous-ensembles assemblés :
          - les VALEURS de l'index BOM serial-subassembly du carrier
            (`_build_leaf_to_serial_subassembly_index` → Culasse-asm B1 386 /
            B2 387 / Short-bloc 983), ET
          - le `refurbished_product_id` de chaque SOUS-OF enfant (la culasse
            qu'il fabrique).
        Les cores bruts sont des FEUILLES de cet index (clés), jamais des valeurs
        → exclus proprement. Le moteur re-produit (carrier) n'est pas un
        sous-ensemble → exclu aussi.

        Robuste : recordsets vides si rien de résolu (pas de crash).
        """
        empty = self.env['stock.lot']
        buckets = {'culasse': empty, 'bloc': empty, 'vilo': empty, 'ims': empty}
        if not motor_lot:
            return buckets
        # OF carrier (sans parent de préférence) le plus récent porteur du VIN.
        Order = self.env['engine.refurbish.order']
        carrier = Order.search(
            [('lot_id', '=', motor_lot.id),
             ('parent_refurbish_order_id', '=', False)],
            order='create_date desc', limit=1,
        ) or Order.search(
            [('lot_id', '=', motor_lot.id)],
            order='create_date desc', limit=1,
        )
        if not carrier:
            return buckets
        orders = carrier | carrier.child_refurbish_order_ids

        # Set des produits = vrais sous-ensembles assemblés (anti-core-brut).
        allowed = self.env['product.product']
        if carrier.bom_id:
            index = carrier.bom_id._build_leaf_to_serial_subassembly_index()
            for sub in index.values():
                allowed |= sub
        allowed |= carrier.child_refurbish_order_ids.refurbished_product_id

        for order in orders:
            produce_moves = order.move_ids.filtered(
                lambda m: m.state == 'done'
                and m.location_id.usage == 'production'
            )
            for line in produce_moves.move_line_ids:
                lot = line.lot_id
                if not lot or lot.product_id.tracking != 'serial':
                    continue
                if lot.product_id not in allowed:
                    continue
                bucket = self._engine_warranty_bucket_for(lot.product_id)
                if bucket and lot not in buckets[bucket]:
                    buckets[bucket] |= lot
        return buckets

    @api.model
    def _engine_has_liners(self, motor_lot):
        """v19.0.38.273.0 — le moteur a-t-il reçu des CHEMISES (fonte) ?

        Les chemises sont les pièces OPTIONNELLES posées au rectif bloc
        (wizard pièces optionnelles → consume_optional_part, marqueur
        `engine_is_optional_part` sur le move, seul traceur existant — pas de
        bom_line_id ni de verdict CQ). Détection sur TOUS les OF porteurs du
        VIN (et leurs sous-OF) : couvre aussi le dossier d'ORIGINE d'une
        garantie (même lot préservé) — un moteur chemisé à la fabrication
        reste chemisé sur le duplicata.
        """
        if not motor_lot:
            return False
        orders = self.env['engine.refurbish.order'].search(
            [('lot_id', '=', motor_lot.id)],
        )
        orders |= orders.child_refurbish_order_ids
        return bool(orders.move_ids.filtered(
            lambda m: m.engine_is_optional_part and m.state == 'done'
            and m.quantity
        ))

    @api.model
    def _get_report_values(self, docids, data=None):
        data = data or {}
        docs = self.env['stock.lot'].browse(docids)

        # v19.0.38.273.0 — données du wizard d'émission réellement IMPRIMÉES
        # (avant : palier / date de départ / durée / note passés mais ignorés
        # par le template — cases durée et « chemisé » codées en dur).
        tier = (
            self.env['engine.warranty.tier'].browse(data['warranty_tier_id'])
            if data.get('warranty_tier_id') else self.env['engine.warranty.tier']
        )
        start_date_fmt = ''
        if data.get('warranty_start_date'):
            start_date_fmt = format_date(
                self.env, data['warranty_start_date'], date_format='dd/MM/yyyy',
            )

        motor_data = {}
        for doc in docs:
            real_of = self.env['engine.refurbish.order'].search(
                [('lot_id', '=', doc.id)],
                order='create_date desc', limit=1,
            )
            buckets = self._engine_warranty_subassembly_lots(doc)
            motor_data[doc.id] = {
                'assembly_mo': real_of,
                'usinage_mos': real_of,
                'bloc_numbers': ', '.join(buckets['bloc'].mapped('name')),
                'culasse_numbers': ', '.join(buckets['culasse'].mapped('name')),
                'vilo_numbers': ', '.join(buckets['vilo'].mapped('name')),
                'ims_numbers': ', '.join(buckets['ims'].mapped('name')),
                # Le wizard (case modifiable) prime ; sans wizard (impression
                # directe), détection automatique depuis les moves.
                'has_liners': (
                    data['warranty_has_liners']
                    if 'warranty_has_liners' in data
                    else self._engine_has_liners(doc)
                ),
            }

        return {
            'doc_ids': docids,
            'doc_model': 'stock.lot',
            'docs': docs,
            'motor_data': motor_data,
            'warranty_tier_name': tier.name or '',
            'warranty_start_date_fmt': start_date_fmt,
            'warranty_duration_months': data.get('warranty_duration_months') or 0,
            'warranty_additional_note': data.get('warranty_additional_note') or '',
        }


# ---------------------------------------------------------------------------
# Rapport intervention garantie (Plan 04 §3.5)
# ---------------------------------------------------------------------------

class ReportEngineWarrantyIntervention(models.AbstractModel):
    """Rapport intervention garantie (modèle engine.dossier, type_OF=GARANTIE).

    Consolidation : dossier d'origine, symptôme, sous-ensembles démontés,
    actions effectuées (workorders), couverture garantie et montant facturé.
    """

    _name = 'report.octavize_check_engine.engine_warranty_intervention'
    _description = 'Engine Warranty Intervention Report'

    @api.model
    def _get_report_values(self, docids, data=None):
        docs = self.env['engine.dossier'].browse(docids)

        dossier_data = {}
        for doc in docs:
            motor = doc.lot_id
            original_dossier = doc.original_dossier_id

            dismantled_lots = self.env['stock.lot']
            for prod in doc.production_ids:
                dismantled_lots |= prod.lot_id
            dismantled_lots = dismantled_lots.sorted('create_date')

            actions_performed = []
            for prod in doc.production_ids.sorted('create_date'):
                for wo in prod.operation_ids.sorted('sequence'):
                    actions_performed.append({
                        'mo_name': prod.name or '',
                        'name': wo.name or '',
                        'duration': wo.duration or 0.0,
                        'state': wo.state or '',
                    })

            invoiced_amount = 0.0
            sale_orders = doc.sale_order_ids.filtered(
                lambda so: so.state in ('sale', 'done')
            )
            if sale_orders:
                invoiced_amount = sum(sale_orders.mapped('amount_untaxed'))

            currency = (
                doc.currency_id
                if doc.currency_id
                else self.env.company.currency_id
            )

            dossier_data[doc.id] = {
                'motor': motor,
                'original_dossier': original_dossier,
                'dismantled_lots': dismantled_lots,
                'actions_performed': actions_performed,
                'invoiced_amount': invoiced_amount,
                'currency': currency,
            }

        return {
            'doc_ids': docids,
            'doc_model': 'engine.dossier',
            'docs': docs,
            'dossier_data': dossier_data,
        }
