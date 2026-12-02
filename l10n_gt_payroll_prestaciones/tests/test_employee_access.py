# -*- coding: utf-8 -*-
"""Un usuario de Empleados (sin Nómina) puede crear y abrir empleados: la
pestaña de prestaciones, que lee líneas de recibos, no se le muestra."""
from odoo.tests import Form, TransactionCase, tagged


@tagged("post_install", "-at_install", "l10n_gt")
class TestEmployeeAccess(TransactionCase):

    def test_usuario_rrhh_sin_nomina_crea_empleado(self):
        user = self.env["res.users"].create({
            "name": "RRHH sin nómina", "login": "rrhh_sin_nomina",
            "groups_id": [(6, 0, [self.env.ref("hr.group_hr_user").id,
                                  self.env.ref("base.group_user").id])]})
        self.assertFalse(user.has_group("hr_payroll.group_hr_payroll_user"))
        Employee = self.env["hr.employee"].with_user(user)
        arch = Employee.get_views([(False, "form")])["views"]["form"]["arch"]
        self.assertNotIn("l10n_gt_liab_total", arch)
        form = Form(Employee)
        form.name = "Colaborador nuevo"
        emp = form.save()
        Form(emp)  # abrirlo de nuevo tampoco falla
