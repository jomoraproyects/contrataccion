from django.urls import path

from . import views

app_name = "procesos"

urlpatterns = [
    path("", views.lista_procesos, name="lista"),
    path("contratacion/", views.lista_contratacion, name="contratacion"),
    path("rechazados/", views.lista_rechazados, name="rechazados"),
    path("archivados/", views.lista_archivados, name="archivados"),
    path("trazabilidad/", views.trazabilidad, name="trazabilidad"),
    path("indicadores/", views.indicadores, name="indicadores"),
    path("indicadores/exportar/<str:formato>/", views.exportar_indicadores, name="exportar_indicadores"),
    path("notificaciones/<int:pk>/leida/", views.marcar_notificacion_leida, name="notificacion_leida"),
    path("notificaciones/leidas/", views.marcar_notificaciones_leidas, name="notificaciones_leidas"),
    path("candidatos/consultar-cedula/", views.consultar_candidato_cedula, name="consultar_candidato_cedula"),
    path("nuevo/", views.crear_proceso, name="crear"),
    path("candidato/<int:pk>/", views.detalle_proceso, name="detalle"),
    path("candidato/<int:pk>/editar/", views.editar_proceso_gerencia, name="proceso_editar"),
    path("candidato/<int:pk>/actividad/", views.cambiar_actividad_proceso, name="proceso_actividad"),
    path("candidato/<int:pk>/reabrir/", views.reabrir_proceso_gerencia, name="proceso_reabrir"),
    path("candidato/<int:pk>/eliminar/", views.eliminar_proceso_gerencia, name="proceso_eliminar"),
    path("usuarios/", views.lista_usuarios, name="usuarios"),
    path("usuarios/nuevo/", views.crear_usuario, name="usuario_crear"),
    path("usuarios/nuevo/contratacion/", views.crear_usuario,
         {"rol_fijo": "CONTRATACION"}, name="usuario_crear_contratacion"),
    path("usuarios/<int:pk>/editar/", views.editar_usuario, name="usuario_editar"),
    path("usuarios/<int:pk>/password/", views.cambiar_password_usuario, name="usuario_password"),
]
