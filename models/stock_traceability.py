# -*- coding: utf-8 -*-
# Part of Octavize. Proprietary — Odoo Enterprise Edition License v1 (OEEL-1).

from odoo import api, models


class StockTraceabilityReport(models.TransientModel):
    _inherit = "stock.traceability.report"

    @api.model
    def _get_linked_move_lines(self, move_line):
        """On delivery pickings, surface MO components directly under the
        delivered motor.

        When the traceability report unfolds an outgoing delivery move line
        that originates from a Manufacturing Order (the motor produced by
        the MO), return that MO's raw-material move lines as direct
        children. This way the user sees all components consumed by the MO
        right under the main product, without having to traverse the
        intermediate MO finished move node.
        """
        move_lines, is_used = super()._get_linked_move_lines(move_line)
        if move_lines:
            return move_lines, is_used

        picking = move_line.picking_id
        if not picking or picking.picking_type_code != "outgoing":
            return move_lines, is_used

        production = self._engine_find_origin_production(move_line)
        if not production:
            return move_lines, is_used

        # v19.0.38.37.0 — uniquement les pièces CONSOMMÉES à l'assemblage (sous le
        # moteur livré), pas tous les moves de l'OF (move_ids = tout).
        component_lines = production.assembly_consume_move_ids.move_line_ids.filtered(
            lambda ml: ml.state == "done"
        )
        if component_lines:
            move_lines = component_lines
        return move_lines, is_used

    @api.model
    def _engine_find_origin_production(self, move_line):
        """Find the originating ``mrp.production`` for a delivery move line.

        First walks ``move_orig_ids`` upstream to find an MO finished move.
        Falls back to the picking's ``lot_id`` when the delivery move was
        created manually by ``action_create_delivery_picking`` (which does
        not chain ``move_orig_ids`` back to the MO).
        Returns the production record, or empty recordset if none.
        """
        Production = self.env["engine.refurbish.order"]
        visited = set()
        todo = list(move_line.move_id.move_orig_ids)
        while todo:
            move = todo.pop(0)
            if move.id in visited:
                continue
            visited.add(move.id)
            if move.engine_refurbish_order_id:
                return move.engine_refurbish_order_id
            todo.extend(move.move_orig_ids)

        picking = move_line.picking_id
        motor = picking.lot_id if picking else False
        if motor:
            production = Production.search(
                [
                    ("lot_id", "=", motor.id),
                    ("state", "=", "done"),
                ],
                order="date_finished desc, id desc",
                limit=1,
            )
            if production:
                return production
        return Production
