# -*- coding: utf-8 -*-
"""Horas extra tomadas de Asistencias: con el origen 'attendance' la nómina no
vuelve a calcular, usa las horas extra VALIDADAS de cada asistencia. Lo que se
corrige allá es lo que llega al recibo, y el botón lo captura sin copiar a mano."""
from datetime import date, datetime
from unittest.mock import patch

import pytz

from odoo.addons.resource.models.utils import Intervals
from odoo.tests import TransactionCase, tagged


@tagged("post_install", "-at_install", "l10n_gt")
class TestOvertimeFromAttendance(TransactionCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.company.l10n_gt_overtime_source = "attendance"
        cls.env.company.attendance_overtime_validation = "no_validation"
        cls.env.company.overtime_company_threshold = 0
        cls.env.company.overtime_employee_threshold = 0
        # Jornada de obra: todos los días, 8 h con almuerzo (como en MRO).
        cls.calendar = cls.env["resource.calendar"].create({
            "name": "Obra todos los días 8-17 con almuerzo",
            "tz": "America/Guatemala",
            "attendance_ids": [(5, 0, 0)] + [
                (0, 0, {"name": "d%s %s" % (d, p), "dayofweek": str(d),
                        "hour_from": f, "hour_to": t, "day_period": p})
                for d in range(7)
                for f, t, p in ((8, 12, "morning"), (12, 13, "lunch"),
                                (13, 17, "afternoon"))],
        })
        cls.structure = cls.env.ref("l10n_gt_payroll.structure_gt_ordinaria")
        cls.emp = cls.env["hr.employee"].create({
            "name": "Empleado Validadas", "l10n_gt_igss_applies": True,
            "resource_calendar_id": cls.calendar.id, "tz": "America/Guatemala"})
        cls.contract = cls.env["hr.contract"].create({
            "name": "c", "employee_id": cls.emp.id, "wage": 4800.0,
            "l10n_gt_bonif_incentivo": 250.0, "state": "open",
            "date_start": "2026-01-01", "resource_calendar_id": cls.calendar.id,
            "structure_type_id": cls.structure.type_id.id,
        })
        cls.tz = pytz.timezone("America/Guatemala")

    def _att(self, day, h_in, h_out):
        """Asistencia en hora local de Guatemala, en octubre de 2026."""
        def utc(h):
            hh, mm = int(h), int(round((h - int(h)) * 60))
            local = self.tz.localize(datetime(2026, 10, day, hh, mm))
            return local.astimezone(pytz.utc).replace(tzinfo=None)
        return self.env["hr.attendance"].create({
            "employee_id": self.emp.id, "check_in": utc(h_in), "check_out": utc(h_out)})

    def _rest_att(self, day, h_in, h_out):
        """Asistencia en un día que Asistencias considera de descanso.

        Imita lo que hace un día de descanso marcado en el control de
        asistencia (otro módulo): ese día el empleado no tiene horas previstas.
        """
        Employee = type(self.env["hr.employee"])
        original = Employee._get_expected_attendances
        rest = date(2026, 10, day)

        def without_rest_day(employee, date_from, date_to):
            intervals = original(employee, date_from, date_to)
            return Intervals([i for i in intervals if i[0].date() != rest])

        with patch.object(Employee, "_get_expected_attendances", without_rest_day):
            return self._att(day, h_in, h_out)

    def _slip(self):
        slip = self.env["hr.payslip"].create({
            "name": "n", "employee_id": self.emp.id, "contract_id": self.contract.id,
            "struct_id": self.structure.id,
            "date_from": "2026-10-01", "date_to": "2026-10-31"})
        slip.compute_sheet()
        return slip

    # -- la recomendación sale de Asistencias ------------------------------

    def test_toma_las_horas_validadas(self):
        a1 = self._att(27, 7.0, 19.0)          # jornada larga
        a2 = self._att(28, 8.0, 17.0 + 5 / 60)  # 5 minutos de más: no cuenta
        slip = self._slip()
        self.assertGreater(a1.validated_overtime_hours, 2.0)
        self.assertLess(a2.validated_overtime_hours, 0.25)
        self.assertAlmostEqual(
            slip.l10n_gt_overtime_detected, round(a1.validated_overtime_hours, 2), places=2)
        self.assertEqual(slip.l10n_gt_overtime_detected_days, 1)

    def test_corregir_en_asistencias_cambia_la_recomendacion(self):
        """El punto de tomar las validadas: se edita en un solo lugar."""
        a1 = self._att(27, 7.0, 19.0)
        slip = self._slip()
        self.assertGreater(slip.l10n_gt_overtime_detected, 2.0)
        a1.validated_overtime_hours = 1.5
        slip.invalidate_recordset()
        self.assertAlmostEqual(slip.l10n_gt_overtime_detected, 1.5, places=2)

    def test_descanso_marcado_todo_es_extra(self):
        """Día con jornada en el horario pero sin horas previstas en Asistencias:
        es un descanso trabajado, y todas sus horas se recomiendan."""
        rest = self._rest_att(24, 8.0, 17.0)
        normal = self._att(26, 8.0, 17.0)
        slip = self._slip()
        self.assertAlmostEqual(rest.validated_overtime_hours, rest.worked_hours, places=2)
        self.assertAlmostEqual(normal.validated_overtime_hours, 0.0, places=2)
        self.assertEqual(slip.l10n_gt_rest_worked, 1)
        self.assertAlmostEqual(
            slip.l10n_gt_overtime_detected, round(rest.worked_hours, 2), places=2)
        self.assertIn("descanso", slip.l10n_gt_overtime_detail)

    def test_no_usa_la_regla_del_domingo(self):
        """Con este origen, un domingo de jornada normal es un día normal: el
        descanso lo decide Asistencias, no el día de la semana."""
        self.env.company.l10n_gt_rest_day_rule = "sunday"
        self._att(25, 8.0, 17.0)   # domingo 25/10, jornada exacta
        slip = self._slip()
        self.assertEqual(slip.l10n_gt_rest_worked, 0)
        self.assertAlmostEqual(slip.l10n_gt_overtime_detected, 0.0, places=2)

    def test_asueto_todo_es_extra(self):
        self.env["resource.calendar.leaves"].create({
            "name": "Día de la Revolución",
            "date_from": datetime(2026, 10, 20, 6, 0), "date_to": datetime(2026, 10, 21, 5, 59, 59),
            "company_id": self.env.company.id,
        })
        a20 = self._att(20, 8.0, 17.0)
        self._att(21, 8.0, 17.0)
        slip = self._slip()
        self.assertEqual(slip.l10n_gt_holiday_worked, 1)
        self.assertAlmostEqual(
            slip.l10n_gt_overtime_detected, round(a20.worked_hours, 2), places=2)

    def test_compensa_horas_resta_los_dias_cortos(self):
        """Quien compensa: un día corto se repone con las horas de más de otro,
        pero el descanso trabajado nunca entra en esa cuenta."""
        self.contract.l10n_gt_overtime_compensates = True
        largo = self._att(19, 7.0, 19.0)    # +3 h
        corto = self._att(20, 8.0, 15.0)    # −2 h
        rest = self._rest_att(24, 8.0, 17.0)
        slip = self._slip()
        self.assertLess(corto.validated_overtime_hours, 0)
        neto = largo.validated_overtime_hours + corto.validated_overtime_hours
        self.assertAlmostEqual(
            slip.l10n_gt_overtime_detected, round(neto + rest.worked_hours, 2), places=2)

    def test_sin_compensar_los_dias_cortos_no_restan(self):
        largo = self._att(19, 7.0, 19.0)
        self._att(20, 8.0, 15.0)
        slip = self._slip()
        self.assertAlmostEqual(
            slip.l10n_gt_overtime_detected, round(largo.validated_overtime_hours, 2), places=2)

    def test_el_origen_por_defecto_no_cambia(self):
        """Quien no elige Asistencias sigue con el cálculo de siempre."""
        self.env.company.l10n_gt_overtime_source = "schedule"
        a1 = self._att(27, 7.0, 19.0)
        a1.validated_overtime_hours = 0.0   # no debe importar
        slip = self._slip()
        self.assertAlmostEqual(
            slip.l10n_gt_overtime_detected, round(a1.worked_hours - 8.0, 2), places=2)

    # -- el botón ----------------------------------------------------------

    def test_boton_captura_las_horas_y_el_recibo_las_paga(self):
        a1 = self._att(27, 7.0, 19.0)
        slip = self._slip()
        self.assertFalse(slip.line_ids.filtered(lambda l: l.code == "HEXTD"),
                         "nada se suma solo")
        slip.action_l10n_gt_apply_overtime()
        horas = round(a1.validated_overtime_hours, 2)
        self.assertAlmostEqual(slip._l10n_gt_input("HE_DIURNA"), horas, places=2)
        self.assertAlmostEqual(slip.l10n_gt_overtime_captured, horas, places=2)
        self.assertTrue(slip.line_ids.filtered(lambda l: l.code == "HEXTD"))

    def test_boton_dos_veces_no_duplica(self):
        self._att(27, 7.0, 19.0)
        slip = self._slip()
        slip.action_l10n_gt_apply_overtime()
        slip.action_l10n_gt_apply_overtime()
        lines = slip.input_line_ids.filtered(lambda l: l.input_type_id.code == "HE_DIURNA")
        self.assertEqual(len(lines), 1)

    def test_boton_actualiza_si_cambia_la_asistencia(self):
        a1 = self._att(27, 7.0, 19.0)
        slip = self._slip()
        slip.action_l10n_gt_apply_overtime()
        a1.validated_overtime_hours = 1.0
        slip.invalidate_recordset()
        slip.action_l10n_gt_apply_overtime()
        self.assertAlmostEqual(slip._l10n_gt_input("HE_DIURNA"), 1.0, places=2)

    def test_boton_no_captura_un_valor_viejo(self):
        """Leer la recomendación, corregir la asistencia y pulsar el botón sin
        nada en medio: se captura lo corregido, no lo que ya se había leído."""
        a1 = self._att(27, 7.0, 19.0)
        slip = self._slip()
        self.assertGreater(slip.l10n_gt_overtime_detected, 2.0)   # queda en caché
        a1.validated_overtime_hours = 1.0
        slip.action_l10n_gt_apply_overtime()
        self.assertAlmostEqual(slip._l10n_gt_input("HE_DIURNA"), 1.0, places=2)

    def test_boton_respeta_las_nocturnas(self):
        a1 = self._att(27, 7.0, 19.0)
        slip = self._slip()
        nocturna = self.env.ref("l10n_gt_payroll.input_he_nocturna")
        slip.write({"input_line_ids": [(0, 0, {"input_type_id": nocturna.id, "amount": 1.0})]})
        slip.action_l10n_gt_apply_overtime()
        total = round(a1.validated_overtime_hours, 2)
        self.assertAlmostEqual(slip._l10n_gt_input("HE_NOCTURNA"), 1.0, places=2)
        self.assertAlmostEqual(slip._l10n_gt_input("HE_DIURNA"), total - 1.0, places=2)

    def test_boton_no_toca_contratos_excluidos(self):
        self.contract.l10n_gt_exclude_overtime = True
        self._att(27, 7.0, 19.0)
        slip = self._slip()
        slip.action_l10n_gt_apply_overtime()
        self.assertEqual(slip._l10n_gt_input("HE_DIURNA"), 0.0)

    def test_boton_no_toca_recibos_cerrados(self):
        self._att(27, 7.0, 19.0)
        slip = self._slip()
        slip.action_payslip_done()
        slip.action_l10n_gt_apply_overtime()
        self.assertEqual(slip._l10n_gt_input("HE_DIURNA"), 0.0)
