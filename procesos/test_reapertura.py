from datetime import timedelta
from io import BytesIO
from unittest.mock import patch

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from openpyxl import load_workbook

from .calendario import sumar_dias_habiles
from .forms import NuevoProcesoForm
from .historicos import calcular_historico
from .models import Candidato, CambioGerencia, Decision, Perfil, ProcesoSeleccion, SeguimientoEtapa
from .notificaciones import construir_notificaciones
from .reportes import calcular_indicadores
from .requisitos import obtener_requisitos


@override_settings(PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"])
class ReabrirRechazoTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.usuarios = {}
        for rol in (Perfil.Rol.GERENTE, Perfil.Rol.VINCULACION, *ProcesoSeleccion.Etapa.values):
            usuario = User.objects.create_user(username=f"reabrir_{rol.lower()}")
            usuario.perfil.rol = rol
            usuario.perfil.save()
            cls.usuarios[rol] = usuario

    def setUp(self):
        self.gerente = self.usuarios[Perfil.Rol.GERENTE]
        self.proceso = ProcesoSeleccion.objects.create(
            nombre="Persona", apellidos="Reapertura", cedula="77123456", celular="3001234567",
            fecha_llegada=timezone.localdate(), vacante="Operaciones",
            creado_por=self.usuarios[Perfil.Rol.VINCULACION],
        )
        self.client.force_login(self.gerente)
        self.url = reverse("procesos:proceso_reabrir", args=[self.proceso.pk])

    def decidir(self, resultado):
        respuestas = {r["codigo"]: "CUMPLE" for r in obtener_requisitos(self.proceso.etapa_actual)}
        if resultado == "RECHAZADO" and respuestas:
            respuestas[next(iter(respuestas))] = "NO_CUMPLE"
        return self.proceso.registrar_decision(
            self.usuarios[Perfil.Rol.RRHH if self.proceso.etapa_actual == ProcesoSeleccion.Etapa.CONTRATACION else self.proceso.etapa_actual], resultado, "Observación original", respuestas,
        )

    def datos(self, **cambios):
        return {
            "motivo": "El área confirmó que rechazó por equivocación.", "confirmar": "on",
            "revision": self.proceso.actualizado_en.isoformat(), **cambios,
        }

    def test_reabre_en_cada_etapa_conservando_aprobaciones_identidad_y_nuevo_plazo(self):
        for etapa in ProcesoSeleccion.Etapa.values:
            with self.subTest(etapa=etapa):
                anteriores = list(self.proceso.decisiones.filter(vigente=True).values_list("pk", flat=True))
                rechazo = self.decidir("RECHAZADO")
                previo = self.proceso.seguimientos.get(etapa=etapa, resultado="RECHAZADO")
                fecha = timezone.now()
                with patch("procesos.models.timezone.now", return_value=fecha):
                    respuesta = self.client.post(self.url, self.datos())
                self.assertRedirects(respuesta, reverse("procesos:detalle", args=[self.proceso.pk]))
                self.proceso.refresh_from_db()
                rechazo.refresh_from_db()
                previo.refresh_from_db()
                self.assertEqual(self.proceso.etapa_actual, etapa)
                self.assertEqual(self.proceso.estado, "LISTO_CONTRATACION" if etapa == "CONTRATACION" else "EN_CURSO")
                self.assertEqual(self.proceso.cedula_proceso_abierto, self.proceso.cedula)
                self.assertFalse(rechazo.vigente)
                self.assertIsNone(rechazo.etapa_vigente)
                self.assertEqual(rechazo.anulada_por_gerencia, self.gerente)
                self.assertEqual(rechazo.observacion, "Observación original")
                self.assertEqual(rechazo.anulada_en, fecha)
                self.assertEqual(previo.resultado, "AJUSTADO")
                self.assertEqual(previo.estado_plazo, "Corregido por Gerencia")
                nuevo = self.proceso.seguimientos.get(fin__isnull=True)
                self.assertEqual(nuevo.etapa, etapa)
                self.assertEqual(nuevo.ciclo, 2)
                self.assertEqual(nuevo.inicio, fecha)
                self.assertEqual(nuevo.fecha_limite, sumar_dias_habiles(fecha, nuevo.plazo_dias))
                self.assertEqual(list(self.proceso.decisiones.filter(vigente=True).values_list("pk", flat=True)), anteriores)
                cambio = self.proceso.cambios_gerencia.first()
                self.assertEqual(cambio.estado_anterior, "RECHAZADO")
                self.assertEqual(cambio.etapa_anterior, cambio.etapa_nueva)
                self.assertIn("equivocación", cambio.descripcion)
                self.assertEqual(Candidato.objects.count(), 1)
                self.assertEqual(ProcesoSeleccion.objects.count(), 1)
                responsable = Perfil.Rol.RRHH if etapa == ProcesoSeleccion.Etapa.CONTRATACION else etapa
                self.assertTrue(self.proceso.puede_decidir(self.usuarios[responsable]))
                self.assertTrue(any(n["id"] == nuevo.pk for n in construir_notificaciones(self.usuarios[responsable])))
                self.decidir("APROBADO")
        self.assertEqual(self.proceso.estado, "CONTRATADO")

    def test_get_solo_confirma_y_el_boton_es_solo_para_gerencia(self):
        self.decidir("RECHAZADO")
        pagina = self.client.get(self.url)
        self.assertContains(pagina, "Persona Reapertura")
        self.assertContains(pagina, "Talento Humano")
        self.assertContains(pagina, 'type="hidden" name="revision"')
        self.assertEqual(ProcesoSeleccion.objects.get(pk=self.proceso.pk).estado, "RECHAZADO")
        self.assertContains(self.client.get(reverse("procesos:detalle", args=[self.proceso.pk])), "Reabrir proceso")
        for rol, usuario in self.usuarios.items():
            if rol == Perfil.Rol.GERENTE:
                continue
            self.client.force_login(usuario)
            for method in (self.client.get, self.client.post):
                self.assertEqual(method(self.url, self.datos()).status_code, 403)
            with self.assertRaises(ValidationError):
                self.proceso.reabrir_rechazo(usuario, "Sin autorización", self.proceso.actualizado_en.isoformat())
        self.assertTrue(self.proceso.decisiones.get().vigente)

    def test_exige_login_csrf_confirmacion_y_motivo(self):
        self.decidir("RECHAZADO")
        anonimo = Client()
        self.assertEqual(anonimo.post(self.url, self.datos()).status_code, 302)
        protegido = Client(enforce_csrf_checks=True)
        protegido.force_login(self.gerente)
        self.assertEqual(protegido.post(self.url, self.datos()).status_code, 403)
        for cambios in ({"motivo": ""}, {"motivo": "     "}, {"motivo": "ab"}, {"motivo": "a" * 2001}, {"confirmar": ""}, {"revision": ""}):
            self.assertEqual(self.client.post(self.url, self.datos(**cambios)).status_code, 200)
            self.proceso.refresh_from_db()
            self.assertEqual(self.proceso.estado, "RECHAZADO")
        self.assertFalse(self.proceso.cambios_gerencia.exists())

    def test_no_reabre_activos_contratados_o_desactivados(self):
        self.assertEqual(self.client.post(self.url, self.datos()).status_code, 302)
        self.assertFalse(self.proceso.cambios_gerencia.exists())
        self.decidir("RECHAZADO")
        self.proceso.activo = False
        self.proceso.save()
        self.client.post(self.url, self.datos())
        self.proceso.refresh_from_db()
        self.assertEqual(self.proceso.estado, "RECHAZADO")
        self.assertFalse(self.proceso.activo)
        self.assertTrue(self.proceso.decisiones.get().vigente)
        self.proceso.activo = True
        self.proceso.save()
        self.client.post(self.url, self.datos())
        self.proceso.refresh_from_db()
        for _ in ProcesoSeleccion.Etapa.values:
            self.decidir("APROBADO")
        self.client.post(self.url, self.datos())
        self.proceso.refresh_from_db()
        self.assertEqual(self.proceso.estado, "CONTRATADO")
        self.assertEqual(self.proceso.cambios_gerencia.count(), 1)

    def test_reintento_y_confirmacion_obsoleta_no_reabren_un_segundo_rechazo(self):
        self.decidir("RECHAZADO")
        datos = self.datos()
        self.client.post(self.url, datos)
        self.client.post(self.url, datos)
        self.proceso.refresh_from_db()
        self.assertEqual(self.proceso.cambios_gerencia.count(), 1)
        segundo = self.decidir("RECHAZADO")
        respuesta = self.client.post(self.url, datos)
        self.assertContains(respuesta, "El proceso cambió")
        segundo.refresh_from_db()
        self.assertTrue(segundo.vigente)
        self.assertEqual(self.proceso.cambios_gerencia.count(), 1)

    def test_colision_cedula_y_fallo_intermedio_no_modifican_parcialmente(self):
        rechazo = self.decidir("RECHAZADO")
        otro = ProcesoSeleccion.objects.create(
            nombre=self.proceso.nombre, apellidos=self.proceso.apellidos, cedula=self.proceso.cedula,
            celular=self.proceso.celular, fecha_llegada=self.proceso.fecha_llegada, vacante="Otra",
            creado_por=self.usuarios[Perfil.Rol.VINCULACION],
        )
        respuesta = self.client.post(self.url, self.datos())
        self.assertContains(respuesta, "otro proceso abierto")
        rechazo.refresh_from_db()
        self.assertTrue(rechazo.vigente)
        otro.activo = False
        otro.save()
        with patch.object(ProcesoSeleccion, "abrir_seguimiento", side_effect=ValidationError("Fallo de prueba")):
            self.assertContains(self.client.post(self.url, self.datos()), "Fallo de prueba")
        rechazo.refresh_from_db()
        self.proceso.refresh_from_db()
        self.assertTrue(rechazo.vigente)
        self.assertEqual(self.proceso.estado, "RECHAZADO")
        self.assertFalse(self.proceso.cambios_gerencia.exists())

    def test_reabrir_no_permite_volver_a_registrar_la_hoja_de_vida(self):
        self.decidir("RECHAZADO")
        self.client.post(self.url, self.datos())
        formulario = NuevoProcesoForm({
            "nombre": self.proceso.nombre, "apellidos": self.proceso.apellidos,
            "cedula": self.proceso.cedula, "celular": self.proceso.celular,
            "fecha_llegada": self.proceso.fecha_llegada.isoformat(), "vacante": "Otra vacante",
        })
        self.assertFalse(formulario.is_valid())
        self.assertIn("cedula", formulario.errors)
        self.client.force_login(self.usuarios[Perfil.Rol.VINCULACION])
        datos = self.client.get(reverse("procesos:consultar_candidato_cedula"), {"cedula": self.proceso.cedula}).json()
        self.assertIsNone(datos["ultimo_rechazo"])
        self.assertTrue(datos["encontrado"])

    def test_reportes_excluyen_rechazo_anulado_pero_conservan_historial(self):
        rechazo = self.decidir("RECHAZADO")
        anterior = self.proceso.seguimientos.get()
        SeguimientoEtapa.objects.filter(pk=anterior.pk).update(fecha_limite=timezone.now() - timedelta(days=2))
        self.client.post(self.url, self.datos(motivo='<script>alert("x")</script> Corrección'))
        self.proceso.refresh_from_db()
        resumen = calcular_indicadores([self.proceso])
        self.assertEqual(resumen["rechazados"], 0)
        self.assertEqual(resumen["por_etapa"][0]["finalizadas"], 0)
        historico = calcular_historico(ProcesoSeleccion.objects.all(), {"agrupacion": "anual"})
        self.assertEqual(sum(f["rechazados"] for f in historico["filas"]), 0)
        detalle = self.client.get(reverse("procesos:detalle", args=[self.proceso.pk]))
        self.assertContains(detalle, "Decisión anulada por Gerencia")
        self.assertNotContains(detalle, '<script>alert("x")</script>')
        self.assertContains(detalle, "&lt;script&gt;")
        traza = self.client.get(reverse("procesos:trazabilidad"))
        self.assertEqual(traza.context["procesos"][0].traza_fuera_tiempo, 0)
        excel = self.client.get(reverse("procesos:exportar_indicadores", args=["xlsx"]))
        hoja = load_workbook(BytesIO(excel.content))["Candidatos"]
        self.assertEqual(hoja["G2"].value, "En curso")
        self.assertNotIn(rechazo.observacion, str(list(hoja.values)))

    def test_rechazo_manual_anterior_no_resucita_en_historicos(self):
        self.proceso.estado = "RECHAZADO"
        self.proceso.save()
        CambioGerencia.objects.create(
            proceso=self.proceso, candidato_nombre=self.proceso.nombre_completo, cedula=self.proceso.cedula,
            tipo="ACTUALIZACION", descripcion="Rechazo manual antiguo", estado_anterior="EN_CURSO",
            estado_nuevo="RECHAZADO", realizado_por=self.gerente,
        )
        self.client.post(self.url, self.datos())
        historico = calcular_historico(ProcesoSeleccion.objects.all(), {"agrupacion": "anual"})
        self.assertEqual(sum(f["rechazados"] for f in historico["filas"]), 0)
        self.proceso.refresh_from_db()
        self.decidir("RECHAZADO")
        historico = calcular_historico(ProcesoSeleccion.objects.all(), {"agrupacion": "anual"})
        self.assertEqual(sum(f["rechazados"] for f in historico["filas"]), 1)
