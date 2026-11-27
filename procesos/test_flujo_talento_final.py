from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .models import Decision, Perfil, ProcesoSeleccion
from .notificaciones import construir_notificaciones
from .requisitos import obtener_requisitos


class FlujoTalentoFinalTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.usuarios = {}
        for rol in (Perfil.Rol.VINCULACION, Perfil.Rol.RRHH, Perfil.Rol.PSICOLOGIA,
                    Perfil.Rol.SEGURIDAD, Perfil.Rol.CONTRATACION):
            usuario = User.objects.create_user(f"flujo_{rol.lower()}")
            usuario.perfil.rol = rol
            usuario.perfil.save(update_fields=["rol"])
            cls.usuarios[rol] = usuario

    def setUp(self):
        self.proceso = ProcesoSeleccion.objects.create(
            nombre="Flujo", apellidos="Final", cedula="89123456", celular="3001234567",
            fecha_llegada=timezone.localdate(), vacante="Operaciones",
            creado_por=self.usuarios[Perfil.Rol.VINCULACION],
        )

    def decidir(self, rol, resultado="APROBADO", fallo=None):
        respuestas = {item["codigo"]: "CUMPLE" for item in obtener_requisitos(self.proceso.etapa_actual)}
        if fallo:
            respuestas[fallo] = "NO_CUMPLE"
        return self.proceso.registrar_decision(self.usuarios[rol], resultado, "Validación realizada", respuestas)

    def hasta_final(self):
        for rol in (Perfil.Rol.RRHH, Perfil.Rol.PSICOLOGIA, Perfil.Rol.SEGURIDAD):
            self.decidir(rol)

    def test_sst_entrega_a_talento_y_exige_documentos_y_firma(self):
        self.hasta_final()
        self.assertEqual(self.proceso.estado, ProcesoSeleccion.Estado.LISTO_CONTRATACION)
        self.assertTrue(self.proceso.puede_decidir(self.usuarios[Perfil.Rol.RRHH]))
        self.assertFalse(self.proceso.puede_decidir(self.usuarios[Perfil.Rol.CONTRATACION]))
        self.assertEqual(len(obtener_requisitos(self.proceso.etapa_actual)), 2)
        with self.assertRaises(ValidationError):
            self.proceso.registrar_decision(self.usuarios[Perfil.Rol.CONTRATACION], "APROBADO", "No autorizado")
        with self.assertRaises(ValidationError):
            self.proceso.registrar_decision(self.usuarios[Perfil.Rol.RRHH], "APROBADO", "Sin checklist")
        with self.assertRaises(ValidationError):
            self.decidir(Perfil.Rol.RRHH, fallo="firma_contrato")
        self.client.force_login(self.usuarios[Perfil.Rol.RRHH])
        self.assertContains(self.client.get(reverse("procesos:lista")), "Flujo Final")
        self.assertContains(self.client.get(reverse("procesos:detalle", args=[self.proceso.pk])), "Firma del contrato")
        self.assertContains(self.client.get(reverse("procesos:contratacion")), "Flujo Final")
        self.assertTrue(construir_notificaciones(self.usuarios[Perfil.Rol.RRHH]))
        self.assertFalse(construir_notificaciones(self.usuarios[Perfil.Rol.CONTRATACION]))
        decision = self.decidir(Perfil.Rol.RRHH)
        self.assertEqual(self.proceso.estado, ProcesoSeleccion.Estado.CONTRATADO)
        self.assertEqual([r["nombre"] for r in decision.verificaciones["requisitos"]],
                         ["Documentos para la contratación", "Firma del contrato"])

    def test_fallo_de_firma_rechaza_y_guarda_motivo(self):
        self.hasta_final()
        decision = self.decidir(Perfil.Rol.RRHH, "RECHAZADO", "firma_contrato")
        self.assertEqual(self.proceso.estado, ProcesoSeleccion.Estado.RECHAZADO)
        self.assertEqual(decision.requisitos_no_cumplidos, ["Firma del contrato"])
        self.assertEqual(self.proceso.motivo_rechazo, "Validación realizada")
