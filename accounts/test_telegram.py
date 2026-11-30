"""Pruebas de la vinculación y los recordatorios por Telegram (TR-73, TR-74)."""
import json
from datetime import timedelta
from unittest import mock

from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import Profile, User
from .telegram import enviar_mensaje_telegram, responder_callback_telegram, teclado_visto

PW = "Secreto-12345"


def mk(email, name, role):
    return User.objects.create_user(username=email, email=email, password=PW, full_name=name, role=role)


class TelegramBase(TestCase):
    def setUp(self):
        self.user = mk("carla@x.com", "Carla Ejecutiva", "ejecutivo")
        Profile.objects.create(user=self.user)

    def login(self):
        self.assertTrue(self.client.login(username=self.user.username, password=PW))

    def profile(self):
        return Profile.objects.get(user=self.user)


class GenerarCodigoTests(TelegramBase):
    def test_requiere_sesion(self):
        r = self.client.post(reverse("telegram_generar_codigo"))
        self.assertEqual(r.status_code, 302)
        self.assertTrue(r["Location"].startswith(reverse("login")))

    def test_solo_acepta_post(self):
        self.login()
        self.assertEqual(self.client.get(reverse("telegram_generar_codigo")).status_code, 405)

    def test_genera_un_codigo_con_vigencia(self):
        self.login()
        r = self.client.post(reverse("telegram_generar_codigo"), follow=True)
        p = self.profile()
        self.assertIsNotNone(p.telegram_link_code)
        self.assertIsNotNone(p.telegram_link_code_expira_en)
        self.assertTrue(p.telegram_link_code_vigente)
        self.assertContains(r, p.telegram_link_code)
    
    @override_settings(TELEGRAM_BOT_USERNAME="QuedamosRemindersBot")
    def test_el_link_directo_incluye_el_codigo_vigente(self):
        self.login()
        self.client.post(reverse("telegram_generar_codigo"))
        p = self.profile()
        self.assertEqual(p.telegram_link_url, f"https://t.me/QuedamosRemindersBot?start={p.telegram_link_code}")

    @override_settings(TELEGRAM_BOT_USERNAME="")
    def test_sin_username_configurado_no_hay_link(self):
        self.login()
        self.client.post(reverse("telegram_generar_codigo"))
        p = self.profile()
        self.assertEqual(p.telegram_link_url, "")


@override_settings(TELEGRAM_WEBHOOK_SECRET="")
class WebhookTests(TelegramBase):
    def post_mensaje(self, chat_id, texto):
        body = json.dumps({"message": {"chat": {"id": chat_id}, "text": texto}})
        return self.client.post(reverse("telegram_webhook"), data=body, content_type="application/json")

    @mock.patch("accounts.views.enviar_mensaje_telegram")
    def test_un_codigo_valido_vincula_el_chat_id(self, enviar_mock):
        p = self.profile()
        p.telegram_link_code = "ABC123"
        p.telegram_link_code_expira_en = timezone.now() + timedelta(minutes=5)
        p.save()

        r = self.post_mensaje(999888777, "/vincular ABC123")

        self.assertEqual(r.status_code, 200)
        p.refresh_from_db()
        self.assertEqual(p.telegram_chat_id, "999888777")
        self.assertIsNotNone(p.telegram_vinculado_en)
        self.assertIsNone(p.telegram_link_code)
        enviar_mock.assert_called_once()
        self.assertEqual(enviar_mock.call_args[0][0], "999888777")

    @mock.patch("accounts.views.enviar_mensaje_telegram")
    def test_un_start_con_codigo_valido_vincula_igual_que_vincular(self, enviar_mock):
        """Mejora de TR-73: el link directo de Telegram manda /start CODIGO, debe vincular igual."""
        p = self.profile()
        p.telegram_link_code = "ABC123"
        p.telegram_link_code_expira_en = timezone.now() + timedelta(minutes=5)
        p.save()

        r = self.post_mensaje(999888777, "/start ABC123")

        self.assertEqual(r.status_code, 200)
        p.refresh_from_db()
        self.assertEqual(p.telegram_chat_id, "999888777")
        self.assertIsNotNone(p.telegram_vinculado_en)

    @mock.patch("accounts.views.enviar_mensaje_telegram")
    def test_un_codigo_ya_usado_no_vuelve_a_funcionar(self, enviar_mock):
        p = self.profile()
        p.telegram_link_code = "ABC123"
        p.telegram_link_code_expira_en = timezone.now() + timedelta(minutes=5)
        p.save()
        self.post_mensaje(111, "/vincular ABC123")

        r = self.post_mensaje(222, "/vincular ABC123")

        self.assertEqual(r.status_code, 200)
        p.refresh_from_db()
        self.assertEqual(p.telegram_chat_id, "111")  # sigue siendo el primero

    @mock.patch("accounts.views.enviar_mensaje_telegram")
    def test_un_codigo_expirado_no_vincula(self, enviar_mock):
        p = self.profile()
        p.telegram_link_code = "VIEJO1"
        p.telegram_link_code_expira_en = timezone.now() - timedelta(minutes=1)
        p.save()

        r = self.post_mensaje(333, "/vincular VIEJO1")

        self.assertEqual(r.status_code, 200)
        p.refresh_from_db()
        self.assertIsNone(p.telegram_chat_id)
        enviar_mock.assert_called_once_with("333", mock.ANY)

    @mock.patch("accounts.views.enviar_mensaje_telegram")
    def test_un_mensaje_sin_relacion_se_ignora(self, enviar_mock):
        r = self.post_mensaje(444, "hola, como estas?")
        self.assertEqual(r.status_code, 200)
        enviar_mock.assert_not_called()

    def test_json_invalido_da_400(self):
        r = self.client.post(reverse("telegram_webhook"), data="no es json", content_type="application/json")
        self.assertEqual(r.status_code, 400)

    def test_solo_acepta_post(self):
        self.assertEqual(self.client.get(reverse("telegram_webhook")).status_code, 405)

    def test_rechaza_sin_el_secreto_correcto_cuando_esta_configurado(self):
        with self.settings(TELEGRAM_WEBHOOK_SECRET="un-secreto"):
            r = self.post_mensaje(123, "/vincular ABC123")
        self.assertEqual(r.status_code, 403)

    @mock.patch("accounts.views.enviar_mensaje_telegram")
    def test_acepta_con_el_secreto_correcto(self, enviar_mock):
        p = self.profile()
        p.telegram_link_code = "ABC123"
        p.telegram_link_code_expira_en = timezone.now() + timedelta(minutes=5)
        p.save()
        with self.settings(TELEGRAM_WEBHOOK_SECRET="un-secreto"):
            body = json.dumps({"message": {"chat": {"id": 123}, "text": "/vincular ABC123"}})
            r = self.client.post(
                reverse("telegram_webhook"), data=body, content_type="application/json",
                HTTP_X_TELEGRAM_BOT_API_SECRET_TOKEN="un-secreto",
            )
        self.assertEqual(r.status_code, 200)


class DesvincularTests(TelegramBase):
    def test_requiere_sesion(self):
        r = self.client.post(reverse("telegram_desvincular"))
        self.assertEqual(r.status_code, 302)

    def test_borra_la_vinculacion(self):
        p = self.profile()
        p.telegram_chat_id = "555"
        p.telegram_vinculado_en = timezone.now()
        p.save()
        self.login()

        r = self.client.post(reverse("telegram_desvincular"), follow=True)

        p.refresh_from_db()
        self.assertIsNone(p.telegram_chat_id)
        self.assertIsNone(p.telegram_vinculado_en)
        self.assertContains(r, "Desvinculaste")


class EnviarMensajeTelegramTests(TestCase):
    @mock.patch("accounts.telegram.requests.post")
    def test_envio_exitoso_devuelve_true(self, post_mock):
        post_mock.return_value.raise_for_status.return_value = None
        with self.settings(TELEGRAM_BOT_TOKEN="token-de-prueba"):
            ok = enviar_mensaje_telegram("123", "hola")
        self.assertTrue(ok)
        post_mock.assert_called_once()

    @mock.patch("accounts.telegram.requests.post")
    def test_si_falla_el_envio_devuelve_false_sin_lanzar_error(self, post_mock):
        import requests
        post_mock.side_effect = requests.RequestException("sin conexión")
        with self.settings(TELEGRAM_BOT_TOKEN="token-de-prueba"):
            ok = enviar_mensaje_telegram("123", "hola")
        self.assertFalse(ok)

    def test_sin_token_configurado_devuelve_false(self):
        with self.settings(TELEGRAM_BOT_TOKEN=""):
            ok = enviar_mensaje_telegram("123", "hola")
        self.assertFalse(ok)

    @mock.patch("accounts.telegram.requests.post")
    def test_chat_id_invalido_devuelve_false_sin_lanzar_error(self, post_mock):
        import requests
        response = mock.Mock()
        response.raise_for_status.side_effect = requests.HTTPError("400 Client Error: Bad Request")
        post_mock.return_value = response
        with self.settings(TELEGRAM_BOT_TOKEN="token-de-prueba"):
            ok = enviar_mensaje_telegram("chat_id_invalido", "hola")
        self.assertFalse(ok)

    @mock.patch("accounts.telegram.requests.post")
    def test_con_botones_los_manda_como_inline_keyboard(self, post_mock):
        post_mock.return_value.raise_for_status.return_value = None
        with self.settings(TELEGRAM_BOT_TOKEN="token-de-prueba"):
            enviar_mensaje_telegram("123", "hola", botones=teclado_visto(42))
        payload = post_mock.call_args.kwargs["json"]
        self.assertEqual(payload["reply_markup"]["inline_keyboard"][0][0]["callback_data"], "visto:42")

class TecladoVistoTests(TestCase):
    def test_arma_el_boton_con_el_id_de_la_solicitud(self):
        teclado = teclado_visto(99)
        self.assertEqual(teclado, [[{"text": "Ya lo vi ✅", "callback_data": "visto:99"}]])


class ResponderCallbackTelegramTests(TestCase):
    @mock.patch("accounts.telegram.requests.post")
    def test_responde_exitosamente(self, post_mock):
        post_mock.return_value.raise_for_status.return_value = None
        with self.settings(TELEGRAM_BOT_TOKEN="token-de-prueba"):
            ok = responder_callback_telegram("cb1", "listo")
        self.assertTrue(ok)

    def test_sin_token_devuelve_false(self):
        with self.settings(TELEGRAM_BOT_TOKEN=""):
            ok = responder_callback_telegram("cb1")
        self.assertFalse(ok)

@override_settings(TWILIO_AUTH_TOKEN="")
class LlamadaTwimlTests(TestCase):
    def test_devuelve_twiml_con_el_texto_escapado(self):
        r = self.client.get(reverse("llamada_twiml"), {"texto": "Hola <mundo> & cia"})
        self.assertEqual(r.status_code, 200)
        self.assertIn(b"<Say", r.content)
        self.assertIn(b"Hola &lt;mundo&gt; &amp; cia", r.content)

    def test_sin_texto_usa_un_mensaje_por_defecto(self):
        r = self.client.get(reverse("llamada_twiml"))
        self.assertIn(b"recordatorio pendiente", r.content)

@override_settings(TELEGRAM_WEBHOOK_SECRET="")
class VistoConfirmaReunionTests(TestCase):
    def setUp(self):
        self.ejecutivo = mk("visto@x.com", "Ejecutivo Visto", "ejecutivo")
        self.profile = Profile.objects.create(user=self.ejecutivo, telegram_chat_id="555555")

    def _crear_reunion(self, minutos_para_la_reunion=3, confirmado_en=None):
        from meetings.models import MeetingRequest
        return MeetingRequest.objects.create(
            executive=self.ejecutivo,
            created_by=self.ejecutivo,
            status=MeetingRequest.Status.APROBADA,
            approved_start=timezone.now() + timedelta(minutes=minutos_para_la_reunion),
            approved_end=timezone.now() + timedelta(minutes=minutos_para_la_reunion + 30),
            confirmado_en=confirmado_en,
        )

    def _post_update(self, payload):
        return self.client.post(
            reverse("telegram_webhook"),
            data=json.dumps(payload),
            content_type="application/json",
        )

    @mock.patch("accounts.views.enviar_mensaje_telegram")
    def test_visto_confirma_la_reunion_mas_proxima_sin_confirmar(self, enviar_mock):
        solicitud = self._crear_reunion()
        r = self._post_update({"message": {"chat": {"id": 555555}, "text": "/visto"}})
        self.assertEqual(r.status_code, 200)
        solicitud.refresh_from_db()
        self.assertIsNotNone(solicitud.confirmado_en)

    @mock.patch("accounts.views.enviar_mensaje_telegram")
    def test_visto_sin_chat_vinculado_no_rompe(self, enviar_mock):
        r = self._post_update({"message": {"chat": {"id": 999999999}, "text": "/visto"}})
        self.assertEqual(r.status_code, 200)

@override_settings(TELEGRAM_WEBHOOK_SECRET="")
class BotonYaLoViTests(TestCase):
    """TR-75: boton 'Ya lo vi' en linea, alternativa a escribir /visto a mano."""

    def setUp(self):
        self.ejecutivo = mk("boton@x.com", "Ejecutivo Boton", "ejecutivo")
        self.profile = Profile.objects.create(user=self.ejecutivo, telegram_chat_id="777777")

    def _crear_reunion(self, confirmado_en=None):
        from meetings.models import MeetingRequest
        return MeetingRequest.objects.create(
            executive=self.ejecutivo,
            created_by=self.ejecutivo,
            status=MeetingRequest.Status.APROBADA,
            approved_start=timezone.now() + timedelta(minutes=3),
            approved_end=timezone.now() + timedelta(minutes=33),
            confirmado_en=confirmado_en,
        )

    def _post_callback(self, chat_id, data, callback_id="cb1"):
        payload = {
            "callback_query": {
                "id": callback_id,
                "message": {"chat": {"id": chat_id}},
                "data": data,
            }
        }
        return self.client.post(
            reverse("telegram_webhook"), data=json.dumps(payload), content_type="application/json",
        )

    @mock.patch("accounts.views.responder_callback_telegram")
    @mock.patch("accounts.views.enviar_mensaje_telegram")
    def test_click_en_boton_confirma_la_reunion_indicada(self, enviar_mock, responder_mock):
        solicitud = self._crear_reunion()
        r = self._post_callback(777777, f"visto:{solicitud.pk}")
        self.assertEqual(r.status_code, 200)
        solicitud.refresh_from_db()
        self.assertIsNotNone(solicitud.confirmado_en)
        responder_mock.assert_called_once_with("cb1", "¡Listo!")

    @mock.patch("accounts.views.responder_callback_telegram")
    @mock.patch("accounts.views.enviar_mensaje_telegram")
    def test_callback_con_datos_invalidos_solo_responde_sin_romper(self, enviar_mock, responder_mock):
        r = self._post_callback(777777, "algo-que-no-es-visto")
        self.assertEqual(r.status_code, 200)
        responder_mock.assert_called_once_with("cb1")
        enviar_mock.assert_not_called()


@override_settings(TELEGRAM_WEBHOOK_SECRET="")
class DesvincularPorTelegramTests(TestCase):
    """TR-75: comando /desvincular, para cuando ya no se sabe en que cuenta quedo vinculado el chat."""

    def _post_mensaje(self, chat_id, texto):
        body = json.dumps({"message": {"chat": {"id": chat_id}, "text": texto}})
        return self.client.post(reverse("telegram_webhook"), data=body, content_type="application/json")

    @mock.patch("accounts.views.enviar_mensaje_telegram")
    def test_desvincular_borra_el_chat_id_de_la_cuenta_vinculada(self, enviar_mock):
        user = mk("desvinc@x.com", "Usuario Desvinculable", "ejecutivo")
        profile = Profile.objects.create(user=user, telegram_chat_id="321321", telegram_vinculado_en=timezone.now())

        r = self._post_mensaje(321321, "/desvincular")

        self.assertEqual(r.status_code, 200)
        profile.refresh_from_db()
        self.assertIsNone(profile.telegram_chat_id)
        self.assertIsNone(profile.telegram_vinculado_en)

    @mock.patch("accounts.views.enviar_mensaje_telegram")
    def test_desvincular_sin_cuenta_vinculada_no_rompe(self, enviar_mock):
        r = self._post_mensaje(999111999, "/desvincular")
        self.assertEqual(r.status_code, 200)
        enviar_mock.assert_called_once()

class LlamadaTwimlFirmaTests(TestCase):
    @override_settings(TWILIO_AUTH_TOKEN="token-secreto")
    def test_sin_firma_valida_no_bloquea_pero_advierte(self):
        r = self.client.get(reverse("llamada_twiml"), {"texto": "hola"})
        self.assertEqual(r.status_code, 200)

    @override_settings(TWILIO_AUTH_TOKEN="token-secreto")
    @mock.patch("accounts.views.RequestValidator")
    def test_con_firma_valida_devuelve_200(self, validator_cls):
        validator_cls.return_value.validate.return_value = True
        r = self.client.get(
            reverse("llamada_twiml"), {"texto": "hola"},
            HTTP_X_TWILIO_SIGNATURE="firma-cualquiera",
        )
        self.assertEqual(r.status_code, 200)
