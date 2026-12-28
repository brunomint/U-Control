"""Área de dados locais da cópia da nuvem (ver nuvem_local.py / readonly_guard.py).

Sobe um app separado em modo espelho (UCONTROL_READONLY=1) com o 2º banco
(bind 'nuvem') em memória, pra provar que: a escrita na área da nuvem é
liberada e persiste; o guard barra toda outra escrita; e a área nem existe
fora do modo espelho.
"""
import os

import pytest
from werkzeug.security import generate_password_hash

import main as ucontrol_main
from models import User


@pytest.fixture(scope='module')
def nuvem_app():
    anterior = os.environ.get('UCONTROL_READONLY')
    os.environ['UCONTROL_READONLY'] = '1'
    try:
        app = ucontrol_main.create_app(config={
            'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:',
            'SQLALCHEMY_BINDS': {'nuvem': 'sqlite:///:memory:'},
            'TESTING': True,
            'WTF_CSRF_ENABLED': False,
        })
        yield app
    finally:
        if anterior is None:
            os.environ.pop('UCONTROL_READONLY', None)
        else:
            os.environ['UCONTROL_READONLY'] = anterior


@pytest.fixture
def nuvem_client(nuvem_app):
    with nuvem_app.app_context():
        if not User.query.filter_by(username='tester').first():
            ucontrol_main.db.session.add(User(
                username='tester',
                password=generate_password_hash('senha123', method='pbkdf2:sha256')))
            ucontrol_main.db.session.commit()
    c = nuvem_app.test_client()
    c.post('/login', data={'username': 'tester', 'password': 'senha123'})
    return c


def test_cria_aviso_na_nuvem_e_persiste(nuvem_client):
    r = nuvem_client.post('/nuvem/avisos', data={'texto': 'Culto 19h'})
    assert r.status_code in (200, 302)
    pagina = nuvem_client.get('/nuvem/avisos').get_data(as_text=True)
    assert 'Culto 19h' in pagina


def test_cria_evento_na_agenda_e_persiste(nuvem_client):
    r = nuvem_client.post('/nuvem/agenda', data={
        'titulo': 'Ensaio geral', 'quando': '2026-12-31', 'descricao': 'às 20h'})
    assert r.status_code in (200, 302)
    pagina = nuvem_client.get('/nuvem/agenda').get_data(as_text=True)
    assert 'Ensaio geral' in pagina
    assert '31/12/2026' in pagina


def test_cria_nota_e_persiste(nuvem_client):
    r = nuvem_client.post('/nuvem/notas', data={'titulo': 'Lembrete', 'texto': 'trazer cabos'})
    assert r.status_code in (200, 302)
    pagina = nuvem_client.get('/nuvem/notas').get_data(as_text=True)
    assert 'Lembrete' in pagina
    assert 'trazer cabos' in pagina


def test_cria_link_completa_esquema_e_persiste(nuvem_client):
    r = nuvem_client.post('/nuvem/links', data={'nome': 'Site', 'url': 'exemplo.com'})
    assert r.status_code in (200, 302)
    pagina = nuvem_client.get('/nuvem/links').get_data(as_text=True)
    assert 'Site' in pagina
    assert 'https://exemplo.com' in pagina   # esquema completado


def test_cria_usuario_da_nuvem_e_loga(nuvem_app, nuvem_client):
    r = nuvem_client.post('/nuvem/usuarios', data={'username': 'equipe', 'password': 's3nha'})
    assert r.status_code in (200, 302)
    with nuvem_app.app_context():
        from models_nuvem import UserNuvem
        u = UserNuvem.query.filter_by(username='equipe').first()
        assert u is not None and u.id >= 1_000_000   # id na faixa da nuvem
    # cliente novo entra com as credenciais criadas só na nuvem
    c = nuvem_app.test_client()
    c.post('/login', data={'username': 'equipe', 'password': 's3nha'})
    assert c.get('/dashboard').status_code == 200   # 302 -> login se não autenticou


def test_usuario_da_nuvem_com_nome_do_pi_e_rejeitado(nuvem_app, nuvem_client):
    # 'tester' já existe como usuário do Pi (fixture) — nome ambíguo barrado
    nuvem_client.post('/nuvem/usuarios', data={'username': 'tester', 'password': 'x'})
    with nuvem_app.app_context():
        from models_nuvem import UserNuvem
        assert UserNuvem.query.filter_by(username='tester').first() is None


def test_guard_bloqueia_escrita_fora_da_area_nuvem(nuvem_client):
    # No modo espelho, todo POST fora da allowlist (login/logout/static e
    # blueprints da nuvem) é barrado com 403 — inclusive rota inexistente.
    assert nuvem_client.post('/rota-que-nao-existe').status_code == 403


def test_area_nuvem_nao_existe_fora_do_modo_espelho(client):
    # App compartilhado (sem UCONTROL_READONLY): a área da nuvem nem é
    # registrada, então a rota não existe.
    assert client.get('/nuvem/avisos').status_code == 404
