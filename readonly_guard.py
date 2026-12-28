"""Modo espelho só-leitura (cópia na nuvem).

Quando a variável de ambiente ``UCONTROL_READONLY=1`` está ligada, bloqueia
as requisições que gravam dados (POST/PUT/PATCH/DELETE). Serve para a cópia
hospedada em ``nuvem.ucontrolibrjoaoxxiii.com`` (droplet): ela é um espelho
sempre no ar, alimentado pelo Pi a cada poucos minutos. Editar nessa cópia
não teria efeito no Pi e a alteração se perderia no próximo sync — então o
mais seguro é impedir a escrita.

Login e logout continuam liberados, para você conseguir autenticar e ver as
páginas que só aparecem logado. No Pi e no desenvolvimento a variável fica
desligada e nada muda.
"""
import os

from flask import request, jsonify

import nuvem_local


def modo_readonly():
    """True se o U-Control está rodando como espelho só-leitura."""
    return os.environ.get('UCONTROL_READONLY') == '1'


# Endpoints liberados mesmo no modo espelho: autenticação e arquivos estáticos.
_LIBERADOS = {'auth.login', 'auth.logout', 'static'}

_MSG = ('Modo espelho (só leitura): esta é a cópia na nuvem. '
        'Para editar, use o U-Control principal (o Pi).')


def _quer_json():
    return (request.is_json
            or request.headers.get('X-Requested-With') == 'XMLHttpRequest'
            or request.accept_mimetypes.best == 'application/json')


def aplicar_readonly(app):
    """Instala o bloqueio de escrita no app, se o modo espelho estiver ligado."""
    if not modo_readonly():
        return
    app.config['UCONTROL_READONLY'] = True

    @app.before_request
    def _bloquear_escrita():
        if request.method in ('POST', 'PUT', 'PATCH', 'DELETE'):
            if request.endpoint in _LIBERADOS:
                return None
            # Área "Nuvem": dados criados só nesta cópia (2º banco, fora do
            # sync do Pi) — ver nuvem_local.py. Escrita liberada.
            if request.blueprint in nuvem_local.BLUEPRINTS_NUVEM:
                return None
            if _quer_json():
                return jsonify(ok=False, erro=_MSG), 403
            return _MSG, 403

    app.logger.info('U-Control em MODO ESPELHO (somente leitura)')
