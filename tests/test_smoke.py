import os
from werkzeug.security import generate_password_hash

import main as ucontrol_main
from models import DisplayState, User


def _preparado(kind):
    """Preparado de um tipo, de qualquer aparelho (cada teste tem o seu)."""
    from models import StagedContent
    return StagedContent.query.filter_by(kind=kind).first()


def _follow_kind():
    """O que está sendo acompanhado ao vivo, em qualquer aparelho."""
    import display_state
    return next((f["kind"] for f in display_state._follows.values() if f["kind"]), None)


def _operator_socket(app, usuario="tester"):
    """Cliente Socket.IO de um operador logado — os eventos de controle
    do telão exigem login (extensions.OperatorSocketIO). Outro `usuario`
    = outra pessoa (quem cuida de cada tela é por pessoa, destinos.py)."""
    with app.app_context():
        if not User.query.filter_by(username=usuario).first():
            ucontrol_main.db.session.add(User(
                username=usuario,
                password=generate_password_hash("senha123", method="pbkdf2:sha256"),
            ))
            ucontrol_main.db.session.commit()
    http = app.test_client()
    http.post("/login", data={"username": usuario, "password": "senha123"})
    return ucontrol_main.socketio.test_client(app, flask_test_client=http)


def test_create_app_uses_in_memory_db_when_testing(app):
    assert app.config["TESTING"] is True
    assert app.config["SQLALCHEMY_DATABASE_URI"] == "sqlite:///:memory:"


def test_root_redirects_to_login(client):
    response = client.get("/")
    assert response.status_code == 302
    assert "/login" in response.headers["Location"]


def test_login_page_loads(client):
    response = client.get("/login")
    assert response.status_code == 200


def test_data_pt_formats_date_in_portuguese():
    assert ucontrol_main.data_pt("2026-07-08") == "Quarta-feira, 8 de julho de 2026"


def test_data_pt_in_english_when_the_interface_is_english(app):
    with app.test_request_context(headers={"Accept-Language": "en"}):
        assert ucontrol_main.data_pt("2026-07-08") == "Wednesday, July 8, 2026"


def test_data_pt_returns_input_unchanged_on_invalid_date():
    assert ucontrol_main.data_pt("not-a-date") == "not-a-date"


def test_display_state_table_has_media_type_column(app):
    with app.app_context():
        columns = [c.name for c in DisplayState.__table__.columns]
    assert "media_type" in columns


def test_countdown_page_route_resolves_to_blueprint(client):
    response = client.get("/countdown")
    assert response.status_code == 200


def test_start_countdown_broadcasts_and_updates_state(app):
    socket_client = _operator_socket(app)
    socket_client.emit("start_countdown", {"duration_seconds": 60, "label": "Sermão"})
    received = socket_client.get_received()
    events = [msg["name"] for msg in received]
    assert "countdown_start" in events

    state_response = app.test_client().get("/api/countdown/state")
    assert state_response.get_json()["active"] is True
    socket_client.disconnect()


def test_countdown_final_text_marks_celebration_mode_and_reset_clears_it(app):
    """A virada de ano manda um final_text; a tela usa isso pra comemorar no
    zero em vez do 00:00 vermelho. Sem final_text é o cronômetro comum."""
    cliente = _operator_socket(app)
    cliente.emit("start_countdown", {"duration_seconds": 7200,
                                     "label": "Faltam para 2027",
                                     "final_text": "Feliz Ano Novo, 2027!"})
    started = [m for m in cliente.get_received() if m["name"] == "countdown_start"]
    assert started and started[0]["args"][0]["final_text"] == "Feliz Ano Novo, 2027!"
    assert app.test_client().get("/api/countdown/state").get_json()["final_text"] == "Feliz Ano Novo, 2027!"

    cliente.emit("reset_countdown", {})
    cliente.get_received()
    assert app.test_client().get("/api/countdown/state").get_json()["final_text"] == ""
    cliente.disconnect()


def test_set_ticker_broadcasts_and_updates_state(app):
    # o aviso vai pra sala de cada tela (public/monitor/obs), não pra todo
    # mundo — a tela se identifica pra entrar na sala
    tela = ucontrol_main.socketio.test_client(app)
    tela.emit("identify", {"role": "public"})
    socket_client = _operator_socket(app)
    socket_client.emit("set_ticker", {"text": "Bem-vindos!", "target": "all"})
    events = [msg["name"] for msg in tela.get_received()]
    assert "ticker_update" in events
    tela.disconnect()

    ticker_response = app.test_client().get("/api/ticker")
    data = ticker_response.get_json()
    assert data["text"] == "Bem-vindos!"
    assert data["active"] is True
    socket_client.disconnect()


def test_init_countdown_and_ticker_state_hydrate_from_db(app):
    # Simula o que create_app() faz no startup real: lê o rótulo/texto
    # salvos no banco pro estado em memória. Não pode rodar no import do
    # módulo (blueprints/countdown.py, ticker.py) — precisa de app_context.
    from blueprints.countdown import _countdown_state, _save_countdown_config, init_countdown_state
    from blueprints.ticker import _save_ticker_config, init_ticker_state
    import blueprints.ticker as ticker_module

    with app.app_context():
        _save_countdown_config({"label": "Rótulo salvo"})
        _save_ticker_config("Texto salvo")

        init_countdown_state()
        init_ticker_state()

    assert _countdown_state["label"] == "Rótulo salvo"
    assert ticker_module._ticker_text == "Texto salvo"


def test_login_redirects_to_dashboard_and_authenticates(app, client):
    with app.app_context():
        if not User.query.filter_by(username="tester").first():
            user = User(
                username="tester",
                password=generate_password_hash("senha123", method="pbkdf2:sha256"),
            )
            ucontrol_main.db.session.add(user)
            ucontrol_main.db.session.commit()

    response = client.post(
        "/login", data={"username": "tester", "password": "senha123"}
    )
    assert response.status_code == 302
    assert "/dashboard" in response.headers["Location"]

    # /dashboard exige sessão autenticada; client (sem login explícito)
    # segue com o cookie de sessão que o POST acima já deixou setado.
    dashboard_response = client.get("/dashboard")
    assert dashboard_response.status_code == 200


def test_login_with_wrong_password_shows_flash_message(client):
    response = client.post(
        "/login",
        data={"username": "nao-existe", "password": "errada"},
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert "incorretos".encode() in response.data


def test_bible_verse_lookup_returns_joao_3_16(logged_in_client):
    response = logged_in_client.get(
        "/api/bible/verse",
        query_string={"book": "jo", "chapter": 3, "verse_start": 16},
    )
    data = response.get_json()
    assert "Deus amou" in data["verses"][0]["text"]
    assert data["reference"] == "João 3:16"


def test_bible_search_by_reference_resolves_to_joao_3_16(logged_in_client):
    response = logged_in_client.get("/api/bible/search", query_string={"q": "Jo 3:16"})
    data = response.get_json()
    assert data["type"] == "reference"
    assert any("Deus amou" in r["text"] for r in data["results"])


def test_update_bible_broadcasts_and_appends_to_display_log(app):
    socket_client = _operator_socket(app)
    socket_client.emit("update_bible", {"reference": "João 3:16", "text": "..."})
    received = socket_client.get_received()
    events = [msg["name"] for msg in received]
    assert "update_bible" in events
    socket_client.disconnect()


def test_bible_add_and_remove_from_order_target_todays_order(app, logged_in_client):
    # Fase 5.6: unificado na tabela Order (por data) — os botões de bíblia
    # não têm seletor de data, então miram sempre a ordem de hoje.
    import orders_store
    from datetime import date

    today = date.today().isoformat()

    with app.app_context():
        existing = orders_store.load_orders()

    add_response = logged_in_client.post(
        "/api/bible/add_to_order", json={"reference": "João 3:16"}
    )
    add_json = add_response.get_json()
    assert add_json["success"] is True
    assert add_json["date"] == today
    assert "hoje" in add_json["message"]

    with app.app_context():
        order = orders_store.load_orders().get(today, {})
        itens = order.get("itens") or []
        assert any(i.get("isBible") and i.get("reference") == "João 3:16" for i in itens)

    remove_response = logged_in_client.post(
        "/api/bible/remove_from_order", json={"reference": "João 3:16"}
    )
    assert remove_response.get_json()["success"] is True

    with app.app_context():
        order = orders_store.load_orders().get(today, {})
        itens = order.get("itens") or []
        assert not any(i.get("isBible") and i.get("reference") == "João 3:16" for i in itens)
        # limpeza — banco de teste é compartilhado entre todos os testes da sessão
        orders_store.save_orders(existing)


def test_list_audio_returns_json_structure(client):
    response = client.get("/list_audio")
    assert response.status_code == 200
    assert "audios" in response.get_json()


def test_download_audio_without_url_returns_400(logged_in_client):
    response = logged_in_client.post("/download_audio", json={})
    assert response.status_code == 400
    assert "error" in response.get_json()


def test_download_audio_acha_o_ffmpeg_e_explica_video_indisponivel(app, logged_in_client, monkeypatch):
    """No Pi o serviço roda com PATH só do venv: o yt-dlp não achava o
    ffmpeg (/usr/bin). E o alerta trazia o aviso inteiro do yt-dlp."""
    import subprocess
    vistos = {}

    class Falhou:
        returncode = 1
        stderr = ("WARNING: [youtube] No supported JavaScript runtime could be found.\n"
                  "ERROR: [youtube] hEgMTG3Ap1o: Video unavailable")

    monkeypatch.setenv("PATH", "/opt/venv/bin")
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: vistos.update(kw) or Falhou())
    resp = logged_in_client.post("/download_audio", json={"url": "https://youtu.be/hEgMTG3Ap1o"})
    assert resp.status_code == 500
    assert "/usr/bin" in vistos["env"]["PATH"].split(os.pathsep)
    erro = resp.get_json()["error"]
    assert "não está disponível" in erro and "JavaScript" not in erro


def test_upload_audio_guarda_mp3_e_recusa_formato_estranho(app, logged_in_client, tmp_path, monkeypatch):
    import io
    import paths
    monkeypatch.setattr(paths, "AUDIO_DIR", str(tmp_path / "audio"))

    def enviar(dados, nome, **extra):
        return logged_in_client.post("/upload_audio", data={"audio": (io.BytesIO(dados), nome), **extra},
                                     content_type="multipart/form-data")

    resp = enviar(b"ID3 mp3 de teste", "louvor.mp3", song_id="12")
    data = resp.get_json()
    assert resp.status_code == 200 and data["success"]
    assert data["audio_url"].startswith("/static/audio/12_arquivo_") and data["audio_url"].endswith(".mp3")
    salvo = tmp_path / "audio" / os.path.basename(data["audio_url"])
    assert salvo.read_bytes() == b"ID3 mp3 de teste"

    # Trocar por outro arquivo apaga o anterior
    resp2 = enviar(b"outro", "b.mp3", song_id="12", old_audio_url=data["audio_url"])
    assert resp2.status_code == 200 and not salvo.exists()

    assert enviar(b"x", "script.sh").status_code == 400
    assert logged_in_client.post("/upload_audio", data={}, content_type="multipart/form-data").status_code == 400
    # Nenhum temporário sobrando na pasta
    assert [p.suffix for p in (tmp_path / "audio").iterdir()] == [".mp3"]


def test_upload_audio_converte_outros_formatos_para_mp3(app, logged_in_client, tmp_path, monkeypatch):
    import io
    import shutil
    import subprocess
    import paths
    import pytest
    if not shutil.which("ffmpeg"):
        pytest.skip("sem ffmpeg")
    monkeypatch.setattr(paths, "AUDIO_DIR", str(tmp_path / "audio"))
    wav = tmp_path / "t.wav"
    subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "sine=duration=1", str(wav)], check=True)
    resp = logged_in_client.post("/upload_audio", data={"audio": (io.BytesIO(wav.read_bytes()), "ensaio.wav")},
                                 content_type="multipart/form-data")
    assert resp.status_code == 200
    saida = tmp_path / "audio" / os.path.basename(resp.get_json()["audio_url"])
    assert saida.stat().st_size > 0 and saida.suffix == ".mp3"

    ruim = logged_in_client.post("/upload_audio", data={"audio": (io.BytesIO(b"nao e audio"), "x.m4a")},
                                 content_type="multipart/form-data")
    assert ruim.status_code == 400 and list((tmp_path / "audio").glob("*.mp3")) == [saida]


def test_delete_audio_requires_login(client):
    response = client.delete("/delete_audio/nao-existe.mp3")
    assert response.status_code == 302
    assert "/login" in response.headers["Location"]


def test_delete_audio_returns_404_for_missing_file(logged_in_client):
    response = logged_in_client.delete("/delete_audio/nao-existe.mp3")
    assert response.status_code == 404


def test_visiting_lyrics_page_does_not_rewrite_unrelated_song_children(logged_in_client, app):
    # /lyrics/<id> chama save_songs() com a LISTA INTEIRA em toda visita,
    # só pra atualizar last_played de uma música — se o sync fosse um
    # "apaga tudo e reinsere" ingênuo, as seções desta música E das outras
    # 380 seriam recriadas (novos ids de linha) a cada visita.
    from models_songs import Song
    from songs_store import save_songs

    with app.app_context():
        save_songs([
            {"id": 90001, "title": "Música A", "author": "Autor", "sections": [{"title": "Verso", "text": ["la la"]}]},
            {"id": 90002, "title": "Música B", "author": "Autor", "sections": [{"title": "Verso", "text": ["la la"]}]},
        ])
        ids_before = {
            90001: [s.id for s in ucontrol_main.db.session.get(Song, 90001).sections],
            90002: [s.id for s in ucontrol_main.db.session.get(Song, 90002).sections],
        }

    logged_in_client.get("/lyrics/90001")
    logged_in_client.get("/lyrics/90001")

    with app.app_context():
        song_a = ucontrol_main.db.session.get(Song, 90001)
        last_played = song_a.last_played
        ids_after = {
            90001: [s.id for s in song_a.sections],
            90002: [s.id for s in ucontrol_main.db.session.get(Song, 90002).sections],
        }
        ucontrol_main.db.session.delete(song_a)
        ucontrol_main.db.session.delete(ucontrol_main.db.session.get(Song, 90002))
        ucontrol_main.db.session.commit()

    assert last_played is not None
    assert ids_after[90001] == ids_before[90001]
    assert ids_after[90002] == ids_before[90002]


def test_add_search_and_delete_song_round_trip(logged_in_client):
    add_response = logged_in_client.post(
        "/add_song",
        data={
            "title": "Música de Teste",
            "author": "Autor de Teste",
            "sections[]": ["Verso 1"],
            "texts[]": ["Letra de teste aqui"],
        },
    )
    assert add_response.status_code == 200

    search_response = logged_in_client.get("/search", query_string={"q": "Teste"})
    results = search_response.get_json()
    assert len(results) == 1
    song_id = results[0]["id"]
    assert results[0]["title"] == "Música de Teste"

    delete_response = logged_in_client.post(f"/delete_song/{song_id}")
    assert delete_response.status_code == 200


def test_view_song_falls_back_to_todays_order_when_no_order_found(app, client):
    # /view/<id> sem ?order= e sem nenhuma ordem referenciando a música
    # cai no fallback pra ordem de hoje (Fase 5.6 — antes lia
    # order_of_service.json). Cobertura nova: essa rota nunca teve teste.
    # Usa um item bíblico porque é o único pedaço de order_data que o
    # template view_song.html realmente renderiza (bible_items).
    import orders_store
    import songs_store
    from datetime import date

    today = date.today().isoformat()
    with app.app_context():
        existing_orders = orders_store.load_orders()
        existing_songs = songs_store.load_songs()
        song_id = songs_store.get_next_id(existing_songs)
        songs_store.save_songs(existing_songs + [{
            "id": song_id, "title": "Música Fallback", "author": "Autor",
            "sections": [{"title": "Verso", "text": ["la la"]}],
        }])
        orders_store.save_orders(dict(existing_orders, **{
            today: {"itens": [{"isBible": True, "reference": "Salmos 23:1", "title": "📖 Salmos 23:1"}]},
        }))

    response = client.get(f"/view/{song_id}")
    assert response.status_code == 200
    assert "Salmos 23:1".encode() in response.data

    with app.app_context():
        songs_store.save_songs(existing_songs)
        orders_store.save_orders(existing_orders)

    empty_search = client.get("/search", query_string={"q": "Teste"})
    assert empty_search.get_json() == []


def test_clock_and_help_pages_load(client):
    assert client.get("/clock").status_code == 200
    assert client.get("/help").status_code == 200


def test_historico_requires_login(client):
    response = client.get("/historico")
    assert response.status_code == 302
    assert "/login" in response.headers["Location"]


def test_api_historico_clear_empties_the_log(logged_in_client, app):
    from datetime import datetime

    from models import DisplayLog

    with app.app_context():
        ucontrol_main.db.session.add(DisplayLog(type="song", title="x", ts=datetime(2026, 1, 1)))
        ucontrol_main.db.session.commit()

    before = logged_in_client.get("/api/historico").get_json()
    assert len(before) >= 1

    clear_response = logged_in_client.delete("/api/historico")
    assert clear_response.get_json() == {"ok": True}

    after = logged_in_client.get("/api/historico").get_json()
    assert after == []


def test_append_display_log_inserts_a_real_row(app):
    from display_log import append_display_log, clear_display_log, load_display_log

    with app.app_context():
        clear_display_log()
        append_display_log({"type": "bible", "title": "João 3:16"})
        log = load_display_log()

    assert len(log) == 1
    assert log[0]["type"] == "bible"
    assert log[0]["title"] == "João 3:16"
    assert log[0]["url"] is None
    assert "ts" in log[0]


def test_load_display_log_returns_oldest_first(app):
    from display_log import append_display_log, clear_display_log, load_display_log

    with app.app_context():
        clear_display_log()
        append_display_log({"type": "image", "title": "primeira"})
        append_display_log({"type": "image", "title": "segunda"})
        log = load_display_log()

    assert [entry["title"] for entry in log] == ["primeira", "segunda"]


def test_settings_store_save_and_load_round_trip(app):
    from settings_store import load_settings, save_settings

    with app.app_context():
        save_settings({"bible_translation": "nvi"})
        save_settings({"display_bg_dark": True})
        settings = load_settings()

    assert settings["bible_translation"] == "nvi"
    assert settings["display_bg_dark"] is True


def test_image_path_and_saved_urls_round_trip(app):
    from blueprints.display import load_image_path, load_urls, save_image_path, save_urls

    with app.app_context():
        save_image_path("/static/imagens/foo.jpg")
        save_urls({"url1": "http://a", "url2": "http://b", "url3": "", "name1": "Câmera"})
        image = load_image_path()
        urls = load_urls()

    assert image == {"image": "/static/imagens/foo.jpg"}
    assert urls == {"url1": "http://a", "url2": "http://b", "url3": "",
                    "name1": "Câmera", "name2": "", "name3": ""}


def test_download_monitor_launcher_invalid_os_returns_400(client):
    response = client.get("/download-monitor-launcher/xyz")
    assert response.status_code == 400


def test_download_monitor_launcher_windows_returns_bat_attachment(client):
    response = client.get("/download-monitor-launcher/windows")
    assert response.status_code == 200
    assert ".bat" in response.headers["Content-Disposition"]


def test_connect_and_disconnect_update_client_tracking(app):
    import connections

    before = connections.socketio_clients_connected
    socket_client = _operator_socket(app)
    assert connections.socketio_clients_connected == before + 1

    socket_client.disconnect()
    assert connections.socketio_clients_connected == before


def test_identify_as_monitor_is_returned_by_get_monitor_sids(app):
    import connections

    socket_client = _operator_socket(app)
    socket_client.emit("identify", {"role": "monitor"})

    monitor_sids = connections._get_monitor_sids()
    assert len(monitor_sids) >= 1

    socket_client.disconnect()


def test_api_system_status_returns_expected_payload(logged_in_client):
    response = logged_in_client.get("/api/system/status")
    assert response.status_code == 200
    data = response.get_json()
    assert data["online"] is True
    assert data["port"] == 8585
    assert "socketio_clients" in data
    assert "socketio_by_role" in data


def test_orphaned_photo_navigation_handlers_were_removed():
    assert not hasattr(ucontrol_main, "handle_proxima_foto")
    assert not hasattr(ucontrol_main, "handle_anterior_foto")
    assert not hasattr(ucontrol_main, "obter_proxima_foto")


def test_list_image_folders_always_includes_root(client, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    response = client.get("/api/image_folders")
    assert response.get_json() == ["Geral"]


def test_create_image_folder_and_see_it_listed(logged_in_client, tmp_path, monkeypatch):
    (tmp_path / "static" / "imagens").mkdir(parents=True)
    monkeypatch.chdir(tmp_path)

    create_response = logged_in_client.post("/api/image_folders", json={"name": "Louvor"})
    assert create_response.get_json()["status"] == "success"

    folders = logged_in_client.get("/api/image_folders").get_json()
    assert "Louvor" in folders


def test_upload_list_and_delete_image_round_trip(logged_in_client, tmp_path, monkeypatch):
    import io
    from PIL import Image

    (tmp_path / "static" / "imagens").mkdir(parents=True)
    monkeypatch.chdir(tmp_path)

    buffer = io.BytesIO()
    Image.new("RGB", (2, 2), color="red").save(buffer, format="PNG")
    buffer.seek(0)

    upload_response = logged_in_client.post(
        "/upload",
        data={"images": (buffer, "teste.png")},
        content_type="multipart/form-data",
    )
    assert upload_response.status_code == 200
    saved = upload_response.get_json()["saved_files"]
    assert saved == ["teste.png"]

    images = logged_in_client.get("/imagens").get_json()
    assert images == ["/static/imagens/teste.png"]

    delete_response = logged_in_client.post("/delete_image", json={"image_name": "teste.png"})
    assert delete_response.get_json()["status"] == "success"
    assert logged_in_client.get("/imagens").get_json() == []


def test_delete_image_and_folder_reject_path_traversal(logged_in_client, tmp_path, monkeypatch):
    (tmp_path / "static" / "imagens").mkdir(parents=True)
    (tmp_path / "secret.txt").write_text("não deveria ser apagado")
    monkeypatch.chdir(tmp_path)

    delete_response = logged_in_client.post(
        "/delete_image", json={"image_name": "../secret.txt"}
    )
    assert delete_response.get_json()["status"] == "error"
    assert (tmp_path / "secret.txt").exists()

    folder_response = logged_in_client.delete("/api/image_folders/..")
    assert folder_response.status_code == 400
    assert (tmp_path / "static" / "imagens").exists()


def test_orders_store_save_and_load_round_trip(app):
    import orders_store

    with app.app_context():
        existing = orders_store.load_orders()
        # itens vazio é semanticamente "sem itens" (igual .pop('itens', None)
        # do sistema antigo) — por isso não entra na chave de volta, mesmo
        # padrão de chave-ausente-quando-vazio das Fases 5.2/5.4. Usa um
        # item de verdade aqui pra testar fidelidade do conteúdo, não essa
        # ambiguidade de lista vazia.
        sample = dict(existing, **{
            "2026-08-09-teste-store": {"tipo": "culto", "itens": [{"title": "Abertura", "url": "/order"}]},
        })
        assert orders_store.save_orders(sample) is True
        assert orders_store.load_orders().get("2026-08-09-teste-store") == sample["2026-08-09-teste-store"]
        # limpeza — banco de teste é compartilhado entre todos os testes da
        # sessão, remove só a entrada criada aqui, preserva o resto
        orders_store.save_orders(existing)
        assert "2026-08-09-teste-store" not in orders_store.load_orders()


def test_api_order_save_get_delete_round_trip(logged_in_client, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    payload = {
        "tipo": "culto",
        "horario_culto": "19:00",
        "dirigente": "João",
        "pregador": "Pedro",
        "itens": [{"title": "Abertura"}],
    }

    save_response = logged_in_client.post("/api/orders/2026-08-09", json=payload)
    assert save_response.status_code == 200

    get_response = logged_in_client.get("/api/orders/2026-08-09")
    assert get_response.get_json()["dirigente"] == "João"

    delete_response = logged_in_client.delete("/api/orders/2026-08-09")
    assert delete_response.status_code == 200
    assert logged_in_client.get("/api/orders/2026-08-09").status_code == 404


def test_api_template_save_and_delete_round_trip(logged_in_client):
    save_response = logged_in_client.post(
        "/api/templates", json={"name": "Padrão", "items": ["Abertura", "Louvor"]}
    )
    assert save_response.get_json()["ok"] is True
    assert "Padrão" in logged_in_client.get("/api/templates").get_json()

    logged_in_client.delete("/api/templates/Padrão")
    assert "Padrão" not in logged_in_client.get("/api/templates").get_json()


def test_api_section_template_save_and_delete_round_trip(logged_in_client):
    save_response = logged_in_client.post(
        "/api/section-templates/louvor",
        json={"name": "Padrão", "fields": {"dirigente": "João"}},
    )
    assert save_response.get_json()["ok"] is True
    section = logged_in_client.get("/api/section-templates/louvor").get_json()
    assert section["Padrão"]["dirigente"] == "João"

    logged_in_client.delete("/api/section-templates/louvor/Padrão")
    section = logged_in_client.get("/api/section-templates/louvor").get_json()
    assert "Padrão" not in section


def test_legacy_save_and_load_compat_routes(app, logged_in_client):
    # Fase 5.6: /save e /load (sem ?date=) miram a ordem de HOJE na tabela
    # Order, não mais o antigo order_of_service.json (bucket sem data).
    import orders_store
    from datetime import date

    today = date.today().isoformat()
    with app.app_context():
        existing = orders_store.load_orders()

    save_response = logged_in_client.post("/save", json=[{"title": "Item legado", "url": "/order"}])
    assert save_response.status_code == 200

    load_response = logged_in_client.get("/load")
    assert load_response.get_json() == [{"title": "Item legado", "url": "/order"}]

    with app.app_context():
        assert orders_store.load_orders().get(today, {}).get("itens") == [
            {"title": "Item legado", "url": "/order"}
        ]
        # limpeza — banco de teste é compartilhado entre todos os testes da sessão
        orders_store.save_orders(existing)


def test_order_pages_load_with_login(logged_in_client, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert logged_in_client.get("/order").status_code == 200
    assert logged_in_client.get("/order/new").status_code == 200
    assert logged_in_client.get("/order/2026-08-09").status_code == 200


def test_agenda_calendar_dashboard_and_edit_selector_load(logged_in_client, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert logged_in_client.get("/agenda").status_code == 200
    assert logged_in_client.get("/agenda/dashboard").status_code == 200
    assert logged_in_client.get("/agenda/edit").status_code == 200


def test_agenda_detail_shows_real_order_data(logged_in_client, app):
    import orders_store

    with app.app_context():
        existing = orders_store.load_orders()
        orders_store.save_orders(dict(existing, **{"2026-08-09": {"dirigente": "João", "itens": []}}))

    response = logged_in_client.get("/agenda/2026-08-09")
    assert response.status_code == 200
    assert "João".encode() in response.data

    with app.app_context():
        orders_store.save_orders(existing)


def test_agenda_edit_renders_same_template_as_order_edit(logged_in_client, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    agenda_response = logged_in_client.get("/agenda/2026-08-09/edit")
    order_response = logged_in_client.get("/order/2026-08-09")
    assert agenda_response.status_code == 200
    assert order_response.status_code == 200
    # Mesmo template (order_edit.html) por trás das duas rotas — o bloco
    # de dados que só esse template gera confirma isso.
    marker = b'id="order-edit-data"'
    assert marker in agenda_response.data
    assert marker in order_response.data


def test_save_route_and_duplicate_home_route_were_removed(client):
    assert not hasattr(ucontrol_main, "save_route")
    assert not hasattr(ucontrol_main, "home")
    # index() é quem responde em / (sempre venceu; home() nunca era alcançável)
    response = client.get("/")
    assert response.status_code == 302


def test_show_image_updates_display_state_module_live(app):
    # display_state._current_display_mode é reatribuído (não mutado em
    # lugar) pelos handlers — precisa ler via módulo pra pegar o valor
    # vivo, não um `from display_state import ...` que congelaria no
    # momento do import (mesma pegadinha do connections.py).
    import display_state

    socket_client = _operator_socket(app)
    socket_client.emit("show_image", {"image_url": "/static/imagens/teste.jpg"})

    assert display_state._current_display_mode == "image"
    assert display_state._last_image_url == "/static/imagens/teste.jpg"
    socket_client.disconnect()


def test_show_video_updates_display_state_module_live(app):
    import display_state

    socket_client = _operator_socket(app)
    socket_client.emit("show_video", {"video_url": "/static/videos/teste.mp4"})

    assert display_state._current_display_mode == "video"
    assert display_state._video_state["url"] == "/static/videos/teste.mp4"
    assert display_state._video_state["paused"] is False
    socket_client.disconnect()


def test_api_current_display_reflects_last_shown_image(app, client):
    socket_client = _operator_socket(app)
    socket_client.emit("show_image", {"image_url": "/static/imagens/atual.jpg"})
    socket_client.disconnect()

    response = client.get("/api/current-display")
    assert response.status_code == 200
    data = response.get_json()
    assert data["mode"] == "image"
    assert data["image_url"] == "/static/imagens/atual.jpg"


def test_api_monitor_sync_forwards_current_video_to_monitor_sids(app, logged_in_client):
    monitor_client = ucontrol_main.socketio.test_client(app)  # tela, sem login
    monitor_client.emit("identify", {"role": "monitor"})

    presenter_client = _operator_socket(app)
    presenter_client.emit("show_video", {"video_url": "/static/videos/sync.mp4"})
    presenter_client.disconnect()

    monitor_client.get_received()  # limpa os eventos já recebidos até aqui
    response = logged_in_client.post("/api/monitor/sync")
    assert response.status_code == 200

    received = monitor_client.get_received()
    events = [msg["name"] for msg in received]
    assert "display_monitor_video" in events
    payload = next(msg["args"][0] for msg in received if msg["name"] == "display_monitor_video")
    assert payload["video_url"] == "/static/videos/sync.mp4"

    monitor_client.disconnect()


def test_screen_share_offer_relays_to_target_sid(app):
    import connections

    # test_client.eio_sid é o sid de transporte do engine.io, não o
    # request.sid que os handlers usam — pega o sid de verdade via
    # connections.socketio_clients_by_sid (populado pelo handler connect),
    # conectando o receiver sozinho primeiro pra identificar sem ambiguidade.
    receiver = ucontrol_main.socketio.test_client(app)  # tela, sem login
    receiver_sid = next(iter(connections.socketio_clients_by_sid))
    sender = _operator_socket(app)

    sender.emit("screen_share_offer", {"sdp": "fake-sdp", "target_sid": receiver_sid})

    received = receiver.get_received()
    events = [msg["name"] for msg in received]
    assert "screen_share_offer" in events
    payload = next(msg["args"][0] for msg in received if msg["name"] == "screen_share_offer")
    assert payload["sdp"] == "fake-sdp"

    sender.disconnect()
    receiver.disconnect()


def test_update_lyrics_broadcasts_and_updates_display_state(app):
    import display_state

    socket_client = _operator_socket(app)
    socket_client.emit("update_lyrics", {"title": "Seção 1", "text": "Letra de teste"})

    received = socket_client.get_received()
    events = [msg["name"] for msg in received]
    assert "update_lyrics" in events
    assert display_state._current_display_mode == "lyrics"
    payload = dict(display_state._last_lyrics_payload)
    assert set(payload.pop("tema")) == {"fundo", "texto", "transicao", "nome"}   # tema do telão resolvido (temas_store.resolver)
    assert payload == {"title": "Seção 1", "text": "Letra de teste"}
    socket_client.disconnect()


def test_api_lyrics_returns_song_data(logged_in_client, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    add_response = logged_in_client.post(
        "/add_song",
        data={
            "title": "Música de Letras",
            "author": "Autor",
            "sections[]": ["Verso 1"],
            "texts[]": ["Letra aqui"],
        },
    )
    assert add_response.status_code == 200
    songs = logged_in_client.get("/search", query_string={"q": "Letras"}).get_json()
    song_id = songs[0]["id"]

    response = logged_in_client.get(f"/api/lyrics/{song_id}")
    assert response.status_code == 200
    assert response.get_json()["title"] == "Música de Letras"


# ── "Preparar vs. liberar" (StagedContent) ─────────────────────────────

def test_stage_content_persists_and_broadcasts(app):
    from extensions import db
    from models import StagedContent

    socket_client = _operator_socket(app)
    socket_client.emit("stage_content", {
        "kind": "image",
        "payload": {"image_url": "/static/imagens/preparada.jpg"},
        "label": "foto de teste",
    })

    received = socket_client.get_received()
    events = [msg["name"] for msg in received]
    assert "content_staged" in events

    with app.app_context():
        staged = _preparado("image")
        assert staged is not None
        assert staged.payload == {"image_url": "/static/imagens/preparada.jpg"}
        assert staged.label == "foto de teste"

    socket_client.disconnect()


def test_release_staged_content_dispatches_to_real_handler_and_clears_staging(app):
    import display_state
    from extensions import db
    from models import StagedContent

    socket_client = _operator_socket(app)
    socket_client.emit("stage_content", {
        "kind": "image",
        "payload": {"image_url": "/static/imagens/liberar.jpg"},
        "label": "foto",
    })
    socket_client.get_received()

    socket_client.emit("release_staged_content", {"kind": "image"})
    received = socket_client.get_received()
    events = [msg["name"] for msg in received]
    # "display_image" só existe se release chamou o handle_show_image de
    # verdade (não uma reimplementação) — é o mesmo evento que o teste de
    # show_image direto (test_show_image_updates_display_state_module_live)
    # verifica indiretamente via display_state.
    assert "content_released" in events
    assert display_state._last_image_url == "/static/imagens/liberar.jpg"
    assert display_state._current_display_mode == "image"

    with app.app_context():
        assert _preparado("image") is None

    socket_client.disconnect()


def test_discard_staged_content_clears_without_going_live(app):
    import display_state
    from extensions import db
    from models import StagedContent

    socket_client = _operator_socket(app)
    socket_client.emit("stage_content", {
        "kind": "lyrics",
        "payload": {"title": "Nunca vai ao ar", "text": "..."},
        "label": "letra",
    })
    socket_client.get_received()

    socket_client.emit("discard_staged_content", {"kind": "lyrics"})
    received = socket_client.get_received()
    events = [msg["name"] for msg in received]
    assert "content_discarded" in events
    assert "update_lyrics" not in events  # não foi ao ar
    assert display_state._current_display_mode != "lyrics"

    with app.app_context():
        assert _preparado("lyrics") is None

    socket_client.disconnect()


def test_staged_content_kinds_do_not_clobber_each_other(app):
    import display_state
    from extensions import db
    from models import StagedContent

    # Reseta o live-follow (ver blueprints/display.py, _release_kind) —
    # sem isto, um teste anterior que liberou "image" deixaria esse kind
    # marcado como já confirmado, e o stage_content("image") abaixo iria
    # direto ao ar em vez de só preparar, quebrando a premissa deste teste
    # (que é justamente checar que PREPARAR dois kinds ao mesmo tempo não
    # atropela um ao outro).
    display_state._follows.clear()
    import telao
    telao.set_public('clock', '/clock')   # nem foto nem letra na tela
    telao.set_monitor(None)

    socket_client = _operator_socket(app)
    socket_client.emit("stage_content", {"kind": "image", "payload": {"image_url": "/foto.jpg"}, "label": "foto"})
    socket_client.emit("stage_content", {"kind": "lyrics", "payload": {"title": "Refrão"}, "label": "letra"})
    socket_client.get_received()

    with app.app_context():
        assert _preparado("image") is not None
        assert _preparado("lyrics") is not None

    socket_client.disconnect()


def test_api_staged_content_reflects_current_state(app, client):
    import connections
    socket_client = _operator_socket(app)
    socket_client.emit("stage_content", {
        "kind": "bible",
        "payload": {"reference": "João 3:16", "text": "..."},
        "label": "João 3:16",
    })
    client.set_cookie("uc_device", list(connections.socketio_clients_by_sid.values())[-1]["device"])
    socket_client.disconnect()

    response = client.get("/api/staged-content")
    assert response.status_code == 200
    data = response.get_json()
    assert "bible" in data
    assert data["bible"]["label"] == "João 3:16"


def test_get_next_order_skips_empty_calendar_rows(app):
    # O calendário cria linhas vazias pras datas sem culto marcado — o card
    # "Próximo culto" do dashboard tem que pular essas.
    import orders_store
    from extensions import db
    from models_orders import Order

    with app.app_context():
        db.session.add(Order(date="2099-01-02"))
        db.session.commit()
        orders_store.save_order("2099-01-03", {"tipo": "Culto Dominical", "itens": [{"title": "Abertura", "url": "/order"}]})

        found_date, order = orders_store.get_next_order("2099-01-01")
        assert found_date == "2099-01-03"
        assert order["tipo"] == "Culto Dominical"
        assert orders_store.get_next_order("2099-01-04") == (None, {})

        orders_store.save_order("2099-01-03", {})
        db.session.delete(db.session.get(Order, "2099-01-02"))
        db.session.commit()


def test_api_culto_proximo_splits_song_artist_and_builds_team(app, logged_in_client, monkeypatch):
    import datetime as real_datetime
    import blueprints.orders as orders_module
    import orders_store

    class FakeDate(real_datetime.date):
        @classmethod
        def today(cls):
            return cls(2099, 2, 1)

    monkeypatch.setattr(orders_module, "date", FakeDate)
    with app.app_context():
        orders_store.save_order("2099-02-03", {
            "tipo": "Culto Dominical",
            "horario_culto": "18:40",
            "dirigente": "Miquéias",
            "itens": [
                {"title": "Ele É Exaltado | Adhemar de Campos", "url": "/lyrics/349"},
                {"isBible": True, "reference": "Salmos 23", "title": "Salmos 23"},
            ],
            "louvor": {"cantores": ["Bel"], "musicos": [{"instrumento": "Teclado", "pessoa": "Jefferson"}]},
            "midia": {"lider": "Vitor", "palco": "", "visual": "Thaynara"},
        })

    data = logged_in_client.get("/api/culto/proximo").get_json()
    assert data["status"] == "ok"
    assert data["date"] == "2099-02-03"
    assert data["days_until"] == 2
    assert data["horario"] == "18:40"
    assert data["itens"][0] == {"kind": "song", "title": "Ele É Exaltado", "artist": "Adhemar de Campos", "url": "/lyrics/349"}
    assert data["itens"][1]["kind"] == "bible"
    assert {"funcao": "Mídia", "pessoa": "Vitor"} in data["equipe"]
    assert {"funcao": "Teclado", "pessoa": "Jefferson"} in data["equipe"]
    assert {"funcao": "Vozes", "pessoa": "Bel"} in data["equipe"]
    assert not any(e["funcao"] == "Palco" for e in data["equipe"])  # vazio não entra

    with app.app_context():
        orders_store.save_order("2099-02-03", {})


def test_group_activity_merges_consecutive_repeats():
    from blueprints.auth import group_activity

    log = [
        {"type": "image", "title": "/static/imagens/Geral/boas%20vindas.jpg", "ts": "2026-10-08T18:00:00"},
        {"type": "song", "title": "Ele É Exaltado", "ts": "2026-10-08T19:08:00"},
        {"type": "song", "title": "Ele É Exaltado", "ts": "2026-10-08T19:09:00"},
        {"type": "song", "title": "Ele É Exaltado", "ts": "2026-10-08T19:11:00"},
        {"type": "image", "title": "/lyrics/display + /clock", "ts": "2026-10-08T19:12:00"},
    ]
    groups = group_activity(log)

    assert [g["count"] for g in groups] == [1, 3, 1]
    assert groups[0]["target"] == "Cifra + Relógio"
    assert groups[1]["action"] == "Exibiu a letra de"
    assert (groups[1]["first_ts"], groups[1]["last_ts"]) == ("2026-10-08T19:08:00", "2026-10-08T19:11:00")
    assert groups[2]["target"] == "boas vindas.jpg"


def test_redesigned_pages_render_with_theme_and_nav(logged_in_client):
    for path in ("/dashboard", "/control", "/usuarios", "/songs", "/new_song", "/sheet_editor",
                 "/order", "/order/new", "/historico", "/links", "/help", "/bible",
                 "/bible/jo", "/bible/jo/3", "/bible/control/jo/3", "/presenter",
                 "/agenda/dashboard", "/agenda/edit", "/agenda/2099-01-01/admin",
                 "/agenda/2099-01-01/louvor"):
        response = logged_in_client.get(path)
        assert response.status_code == 200, path
        html = response.get_data(as_text=True)
        assert 'class="uc-app"' in html, path
        assert "css/app.css" in html, path
        assert 'class="site-nav"' in html, path
        assert "site-nav-link live" in html, path  # botão do Controle


def test_projector_screens_stay_outside_theme_and_nav(client):
    # Telas de projetor (monitor, cronômetro, relógio) têm visual próprio
    # e ninguém clica nelas — não recebem o app.css nem a barra.
    for path in ("/monitor", "/countdown", "/clock"):
        html = client.get(path).get_data(as_text=True)
        assert "css/app.css" not in html, path
        assert 'class="site-nav"' not in html, path


def test_public_pages_use_theme_without_operator_menu(client):
    # Páginas que a equipe abre sem login (agenda, cifras): tema novo, mas a
    # barra só mostra a marca e "Entrar" — nada do menu do operador.
    for path in ("/login", "/agenda", "/agenda/2099-01-01", "/view"):
        response = client.get(path)
        assert response.status_code == 200, path
        html = response.get_data(as_text=True)
        assert 'class="uc-app"' in html, path
        assert "site-nav-link live" not in html, path



def test_anonymous_socket_cannot_control_screens(app):
    """Sem login, comandos de controle do telão são ignorados — antes
    qualquer visitante do site podia trocar o que aparece no projetor."""
    screen = ucontrol_main.socketio.test_client(app)
    screen.emit("identify", {"role": "public"})
    screen.get_received()

    intruder = ucontrol_main.socketio.test_client(app)
    for event, data in (("show_image", {"image_url": "https://exemplo.com"}),
                        ("set_ticker", {"text": "invasão", "target": "all"}),
                        ("blackout", {"active": True}),
                        ("show_two_urls", {"url1": "/clock", "url2": "/img"}),
                        ("start_countdown", {"duration_seconds": 60}),
                        ("toggle_video_pause", {"paused": False})):
        intruder.emit(event, data)

    events = [msg["name"] for msg in screen.get_received()]
    for blocked in ("display_image", "ticker_update", "blackout", "display_two_urls",
                    "countdown_start", "video_pause"):
        assert blocked not in events, blocked

    intruder.disconnect()
    screen.disconnect()


def test_screens_without_login_can_still_sync_video_reset(app):
    """/monitor e /img não têm login e pedem "pausado no início" ao
    carregar um vídeo — essa forma específica continua aceita."""
    screen = ucontrol_main.socketio.test_client(app)
    screen.emit("identify", {"role": "monitor"})
    screen.emit("toggle_video_pause", {"paused": True})
    events = [msg["name"] for msg in screen.get_received()]
    assert "video_pause" in events
    screen.disconnect()


def test_logged_operator_socket_controls_screens(app):
    screen = ucontrol_main.socketio.test_client(app)
    operator = _operator_socket(app)
    operator.emit("blackout", {"active": False})
    events = [msg["name"] for msg in screen.get_received()]
    assert "blackout" in events
    operator.disconnect()
    screen.disconnect()


def test_presenter_requires_login(client):
    response = client.get("/presenter")
    assert response.status_code == 302
    assert "/login" in response.headers["Location"]


def test_blackout_state_is_sent_to_screen_that_connects_later(app):
    operator = _operator_socket(app)
    operator.emit("blackout", {"active": True})

    late_screen = ucontrol_main.socketio.test_client(app)
    late_screen.emit("identify", {"role": "public"})
    received = late_screen.get_received()
    assert any(m["name"] == "blackout" and m["args"][0]["active"] for m in received)

    operator.emit("blackout", {"active": False})
    other = ucontrol_main.socketio.test_client(app)
    other.emit("identify", {"role": "public"})
    assert not any(m["name"] == "blackout" for m in other.get_received())

    for c in (operator, late_screen, other):
        c.disconnect()


def test_display_public_has_full_screen_blackout_layer(client):
    html = client.get("/lyrics/display/public").get_data(as_text=True)
    assert 'id="blackout-layer"' in html


def _release_photo(op, url):
    op.emit("stage_content", {"kind": "image", "payload": {"image_url": url}, "label": "foto"})
    op.emit("release_staged_content", {"kind": "image"})
    op.get_received()


def test_control_switching_to_other_source_ends_photo_live_follow(app):
    """Depois de liberar uma foto do /presenter, pôr o relógio no telão
    pelo /control faz a próxima foto voltar a esperar o Liberar — antes
    ela entrava por cima do relógio na hora."""
    import display_state

    op = _operator_socket(app)
    _release_photo(op, "/static/imagens/a.jpg")
    assert _follow_kind() == "image"

    op.emit("show_image", {"image_url": "/clock"})
    assert _follow_kind() is None

    op.emit("stage_content", {"kind": "image", "payload": {"image_url": "/static/imagens/b.jpg"}, "label": "b"})
    events = [m["name"] for m in op.get_received()]
    assert "content_staged" in events
    assert display_state._last_image_url == "/clock"
    op.emit("discard_staged_content", {"kind": "image"})
    op.disconnect()


def test_control_staying_on_photos_keeps_live_follow(app):
    import display_state

    op = _operator_socket(app)
    _release_photo(op, "/static/imagens/a.jpg")
    op.emit("show_image", {"image_url": "/static/imagens/galeria.jpg"})
    op.emit("show_image", {"image_url": "/img"})
    assert _follow_kind() == "image"

    op.emit("stage_content", {"kind": "image", "payload": {"image_url": "/static/imagens/c.jpg"}, "label": "c"})
    assert display_state._last_image_url == "/static/imagens/c.jpg"

    op.emit("show_two_urls", {"url1": "/lyrics/display", "url2": "/clock"})
    assert _follow_kind() is None
    op.disconnect()


def _telao_status_events(client):
    return [m["args"][0] for m in client.get_received() if m["name"] == "telao_status"]


def test_telao_status_describes_live_staged_and_follow(app):
    import display_state

    op = _operator_socket(app)
    op.emit("show_image", {"image_url": "/clock"})
    status = _telao_status_events(op)[-1]
    assert status["live"]["label"] == "Relógio"
    assert status["monitor"] is None

    op.emit("stage_content", {"kind": "image", "payload": {"image_url": "/static/imagens/Culto%20Jovem.jpg"},
                              "label": "Culto Jovem.jpg"})
    status = _telao_status_events(op)[-1]
    assert {"kind": "image", "label": "Culto Jovem.jpg"} in status["staged"]

    op.emit("release_staged_content", {"kind": "image"})
    status = _telao_status_events(op)[-1]
    assert status["live"]["label"] == "Foto · Culto Jovem.jpg"
    assert not any(item["kind"] == "image" for item in status["staged"])
    assert status["follow"] == "image" and status["follow_label"] == "Fotos"

    op.emit("stop_live_follow", {})
    status = _telao_status_events(op)[-1]
    assert status["follow"] is None
    assert _follow_kind() is None
    op.disconnect()


def test_telao_status_shows_monitor_when_split_or_public_only(app):
    op = _operator_socket(app)
    op.emit("show_image", {"image_url": "/clock"})
    op.emit("show_two_urls", {"url1": "/lyrics/display", "url2": "/clock"})
    status = _telao_status_events(op)[-1]
    assert status["live"]["label"] == "Relógio"  # a tela pública não divide
    assert status["monitor"]["label"] == "Tela dividida · Cifra + Relógio"

    op.emit("show_image", {"image_url": "/bible/display"})
    assert _telao_status_events(op)[-1]["monitor"] is None

    op.emit("show_image", {"image_url": "/clock", "exclude_monitor": True})
    status = _telao_status_events(op)[-1]
    assert status["live"]["label"] == "Relógio"
    assert status["monitor"]["label"].startswith("Bíblia")
    op.disconnect()


def test_telao_status_route_requires_login(client, logged_in_client):
    assert client.get("/api/telao-status").status_code == 302
    data = logged_in_client.get("/api/telao-status").get_json()
    assert set(data) >= {"live", "monitor", "staged", "mode", "follow", "blackout"}


def test_telao_bar_only_for_logged_operator(client, logged_in_client):
    assert 'id="telao-bar"' in logged_in_client.get("/dashboard").get_data(as_text=True)
    assert 'id="telao-bar"' not in client.get("/agenda").get_data(as_text=True)
    assert 'id="telao-bar"' not in client.get("/lyrics/display/public").get_data(as_text=True)


def test_anonymous_cannot_stop_live_follow(app):
    import display_state

    op = _operator_socket(app)
    op.emit("stage_content", {"kind": "image", "payload": {"image_url": "/static/imagens/x.jpg"}, "label": "x"})
    op.emit("release_staged_content", {"kind": "image"})
    assert _follow_kind() == "image"
    intruder = ucontrol_main.socketio.test_client(app)
    intruder.emit("stop_live_follow", {})
    assert _follow_kind() == "image"
    op.emit("stop_live_follow", {})
    intruder.disconnect()
    op.disconnect()


def test_monitor_sync_copies_lyrics_released_from_other_page(app, client, logged_in_client):
    """Letra liberada pela página da música em Modo Público: o Sincronizar
    leva a letra pro monitor (antes mandava a última fonte do /control)."""
    monitor = ucontrol_main.socketio.test_client(app)  # tela, sem login
    monitor.emit("identify", {"role": "monitor"})
    op = _operator_socket(app)
    op.emit("show_image", {"image_url": "/bible/display"})
    op.emit("set_display_mode", {"exclude_monitor": True, "monitor_only": False})
    op.emit("stage_content", {"kind": "lyrics", "label": "Teu Povo — Coro",
                              "payload": {"songId": 1, "sectionIndex": 0, "title": "Coro", "text": "x", "type": "text"}})
    op.emit("release_staged_content", {"kind": "lyrics"})
    status = [m["args"][0] for m in op.get_received() if m["name"] == "telao_status"][-1]
    assert status["live"]["kind"] == "lyrics"
    assert status["monitor"]["label"].startswith("Bíblia")  # monitor congelado

    monitor.get_received()
    assert client.post("/api/monitor/sync").status_code in (302, 401)  # exige login
    assert logged_in_client.post("/api/monitor/sync").status_code == 200
    sent = [m["args"][0]["url"] for m in monitor.get_received() if m["name"] == "display_monitor_content"]
    # A cifra da mesma seção — o palco não recebe mais a página do público
    assert sent == ["/lyrics/display?song_id=1&section=0&host=monitor"]

    op.emit("set_display_mode", {"exclude_monitor": False, "monitor_only": False})
    op.emit("stop_live_follow", {})
    op.disconnect()
    monitor.disconnect()


def test_bible_display_can_fetch_current_verse(app, client):
    op = _operator_socket(app)
    op.emit("update_bible", {"reference": "João 3:16", "text": "16 Porque Deus amou o mundo",
                             "verses": [{"num": 16, "text": "Porque Deus amou o mundo"}]})
    data = client.get("/api/bible/current").get_json()  # tela sem login
    assert data["reference"] == "João 3:16"
    op.disconnect()


def test_telao_ping_acks_for_operator(app):
    op = _operator_socket(app)
    assert op.emit("telao_ping", {}, callback=True) == {"ok": True}
    op.disconnect()


def test_command_pages_mark_their_command_area(logged_in_client):
    for path in ("/control", "/presenter", "/lyrics/1", "/bible/jo/3", "/bible/control/jo/3/16-16"):
        html = logged_in_client.get(path).get_data(as_text=True)
        assert "data-telao-commands" in html, path


def test_telao_status_shows_slideshow_ticker_countdown_and_stops_them(app):
    op = _operator_socket(app)
    control = _operator_socket(app)
    op.emit("stop_ticker", {"target": "all"})  # outro teste pode ter deixado aviso ligado
    control.emit("slideshow_state", {"running": True, "interval": 7, "count": 12})
    op.emit("set_ticker", {"text": "Bem-vindos", "target": "public"})
    op.emit("start_countdown", {"duration_seconds": 300, "label": "Culto"})
    status = _telao_status_events(op)[-1]
    assert status["slideshow"] == {"interval": 7, "count": 12}
    assert status["ticker"] == {"text": "Bem-vindos", "targets": ["public"]}
    assert status["countdown"]["label"] == "Culto" and not status["countdown"]["paused"]

    control.get_received()
    op.emit("stop_slideshow", {})
    assert any(m["name"] == "slideshow_stop" for m in control.get_received())
    op.emit("stop_ticker", {"target": "all"})
    op.emit("reset_countdown", {})
    status = _telao_status_events(op)[-1]
    assert status["slideshow"] is None and status["ticker"] is None and status["countdown"] is None
    op.disconnect()
    control.disconnect()


def test_slideshow_forgotten_when_its_control_tab_closes(app):
    op = _operator_socket(app)
    control = _operator_socket(app)
    control.emit("slideshow_state", {"running": True, "interval": 5, "count": 3})
    control.disconnect()
    op.emit("telao_ping", {})
    import telao
    assert telao.build_status()["slideshow"] is None
    op.disconnect()


def test_panel_song_api_and_order_bible_urls(logged_in_client):
    data = logged_in_client.get("/api/painel/musica").get_json()
    assert set(data) == {"song_id", "order_date"}


def test_embedded_pages_hide_nav_via_client_detection(logged_in_client):
    html = logged_in_client.get("/presenter").get_data(as_text=True)
    assert "uc-embed" in html  # script que detecta iframe e esconde menu/barra


def test_control_has_panel_tools_and_mode_choice(logged_in_client):
    html = logged_in_client.get("/control").get_data(as_text=True)
    for marker in ('id="ctl-panel"', 'data-page="musica"', 'data-page="biblia"', 'data-page="fotos"',
                   'data-page="ordem"', 'data-open-tool="timer"', 'data-open-tool="split"',
                   'data-mode="public"', 'data-mode="monitor"', 'id="name1"', 'data-slot="left"'):
        assert marker in html, marker
    assert "monitor-mode-btn" not in html  # interruptores antigos saíram


def test_save_urls_requires_login_and_keeps_names(app, client, logged_in_client):
    assert client.post("/save_urls", json={"url1": "x"}).status_code in (302, 400, 401)
    r = logged_in_client.post("/save_urls", json={"url1": "http://cam", "name1": "Câmera",
                                                  "url2": "", "url3": ""})
    assert r.get_json()["status"] == "success"
    assert logged_in_client.get("/load_urls").get_json()["name1"] == "Câmera"


def test_single_gallery_lives_in_presenter(logged_in_client):
    control = logged_in_client.get("/control").get_data(as_text=True)
    assert 'id="imageGallery"' not in control  # galeria do Controle saiu
    assert 'data-open-page="fotos"' in control
    presenter = logged_in_client.get("/presenter").get_data(as_text=True)
    for marker in ('id="imageGallery"', 'id="btnSlideshow"', 'id="slideshowInterval"', 'id="newFolderName"',
                   'id="deleteFolderBtn"', 'id="toggleSelectBtn"', 'id="deleteSelectedBtn"', 'id="fileInput"'):
        assert marker in presenter, marker


def test_each_machine_has_its_own_display_mode(app):
    """Dois /control em PCs diferentes (cookie uc_device diferente): um em
    Só público, outro em Só monitor. Trocar o modo num não troca no outro,
    e cada um manda pra sua tela."""
    import display_state
    monitor = ucontrol_main.socketio.test_client(app)
    monitor.emit("identify", {"role": "monitor"})
    pc_publico = _operator_socket(app)
    pc_palco = _operator_socket(app)
    pc_publico.emit("set_display_mode", {"exclude_monitor": True, "monitor_only": False})
    pc_palco.emit("set_display_mode", {"exclude_monitor": False, "monitor_only": True})
    status = [m["args"][0] for m in pc_publico.get_received() if m["name"] == "telao_status"][-1]
    assert sorted(status["modes"].values()) == ["monitor", "public"]

    monitor.get_received()
    pc_publico.emit("show_image", {"image_url": "/static/imagens/publico.jpg", "use_active_mode": True})
    assert display_state._last_image_url == "/static/imagens/publico.jpg"
    assert not [m for m in monitor.get_received() if m["name"] == "display_monitor_content"]

    pc_palco.emit("show_image", {"image_url": "/static/imagens/palco.jpg", "use_active_mode": True})
    got = [m["args"][0]["url"] for m in monitor.get_received() if m["name"] == "display_monitor_content"]
    assert got == ["/static/imagens/palco.jpg"]
    assert display_state._last_image_url == "/static/imagens/publico.jpg"  # público não mudou

    for op in (pc_publico, pc_palco):
        op.emit("set_display_mode", {"exclude_monitor": False, "monitor_only": False})
        op.disconnect()
    # "Os dois" agora fica guardado (aparelho que não escolheu é 'none')
    assert set(display_state._device_modes.values()) == {"all"}
    monitor.disconnect()


def test_slideshow_show_image_respects_server_mode(app):
    import display_state
    monitor = ucontrol_main.socketio.test_client(app)
    monitor.emit("identify", {"role": "monitor"})
    op = _operator_socket(app)
    op.emit("set_display_mode", {"exclude_monitor": False, "monitor_only": True})
    before = display_state._last_image_url
    monitor.get_received()
    op.emit("show_image", {"image_url": "/static/imagens/slide.jpg", "use_active_mode": True})
    got = [m for m in monitor.get_received() if m["name"] == "display_monitor_content"]
    assert got and got[0]["args"][0]["url"] == "/static/imagens/slide.jpg"
    assert display_state._last_image_url == before  # tela pública não mudou
    op.emit("set_display_mode", {"exclude_monitor": False, "monitor_only": False})
    op.disconnect()
    monitor.disconnect()


def test_letra_route_gives_current_lyrics_to_screens_opening_later(app, client):
    op = _operator_socket(app)
    op.emit("update_lyrics", {"title": "Coro", "text": "Santo, santo", "songId": 1, "type": "text"})
    op.emit("show_image", {"image_url": "/lyrics/display/public"})
    data = client.get("/api/current-display").get_json()
    assert data["mode"] == "lyrics" and data["text"] == "Santo, santo"
    op.disconnect()


def test_cifra_shows_lyrics_to_public_and_cifra_on_monitor(app):
    op = _operator_socket(app)
    op.emit("show_image", {"image_url": "/lyrics/display"})
    status = _telao_status_events(op)[-1]
    assert status["live"]["kind"] == "lyrics"
    assert status["live"]["url"] == "/lyrics/display/public"
    assert status["monitor"]["kind"] == "cifra"
    op.emit("show_image", {"image_url": "/lyrics/display/public"})
    assert _telao_status_events(op)[-1]["monitor"] is None
    op.disconnect()


def test_telao_status_gives_monitor_urls_for_preview(app):
    op = _operator_socket(app)
    op.emit("show_image", {"image_url": "/clock"})
    op.emit("show_monitor_content", {"url": "/lyrics/display"})
    mon = _telao_status_events(op)[-1]["monitor"]
    assert mon["kind"] == "cifra" and mon["url"] == "/lyrics/display"
    op.emit("show_two_urls", {"url1": "/lyrics/display", "url2": "/clock"})
    mon = _telao_status_events(op)[-1]["monitor"]
    assert (mon["url1"], mon["url2"]) == ("/lyrics/display", "/clock")
    op.disconnect()


def test_screens_load_shared_zoom_fit(client):
    for path in ("/monitor", "/lyrics/display/public", "/img"):
        assert "js/zoom_fit.js" in client.get(path).get_data(as_text=True), path


def test_agenda_edit_has_whatsapp_share_buttons(logged_in_client):
    html = logged_in_client.get("/agenda/edit").get_data(as_text=True)
    for marker in ('id="copyWhatsBtn"', 'id="shareMenu"', 'data-format="grid"', 'data-format="light"',
                   'data-format="dark"', 'id="saveMenu"', 'data-save="classic"', 'data-format="classic"', "js/pages/agenda_share.js"):
        assert marker in html, marker


def test_culto_keys_and_current_culto_of_the_day(app):
    from datetime import datetime

    import orders_store as s

    assert (s.key_date("2026-10-04-2"), s.key_seq("2026-10-04-2")) == ("2026-10-04", 2)
    assert (s.key_seq("2026-10-04"), s.make_key("2026-10-04", 1), s.make_key("2026-10-04", 3)) == (1, "2026-10-04", "2026-10-04-3")
    with app.app_context():
        assert s.next_free_key("2031-05-04") == "2031-05-04"
        s.save_order("2031-05-04", {"tipo": "Culto Dominical", "horario_culto": "18:40",
                                    "eventos": [{"titulo": "Ensaio", "hora": "16:00"}]})
        assert s.next_free_key("2031-05-04") == "2031-05-04-2"
        s.save_order("2031-05-04-2", {"tipo": "Escola Bíblica", "horario_culto": "09:00"})
        try:
            # Em ordem de horário, não de chave
            assert [k for k, _ in s.day_orders("2031-05-04")] == ["2031-05-04-2", "2031-05-04"]
            assert s.next_free_key("2031-05-04") == "2031-05-04-3"
            # De manhã é o da manhã; a partir de 1h antes do da noite, o da noite
            assert s.current_key("2031-05-04", datetime(2031, 5, 4, 10, 0)) == "2031-05-04-2"
            assert s.current_key("2031-05-04", datetime(2031, 5, 4, 17, 50)) == "2031-05-04"
            assert s.current_key("2031-05-04", datetime(2031, 5, 4, 7, 0)) == "2031-05-04-2"
            # Outro dia: o primeiro pelo horário
            assert s.current_key("2031-05-04", datetime(2031, 5, 1, 20, 0)) == "2031-05-04-2"
            assert s.get_next_order("2031-05-04", datetime(2031, 5, 1, 20, 0))[0] == "2031-05-04-2"
            assert s.current_key("2031-05-05") == "2031-05-05"
        finally:
            s.save_order("2031-05-04", {})
            s.save_order("2031-05-04-2", {})


def test_second_culto_has_own_pages_and_no_events(logged_in_client):
    c = logged_in_client
    c.post("/api/orders/2031-06-01", json={"tipo": "Culto Dominical", "horario_culto": "18:40",
                                           "eventos": [{"titulo": "Ensaio do louvor", "hora": "16:00"}]})
    try:
        # "Novo culto" abre o louvor da próxima chave livre
        r = c.get("/agenda/2031-06-01/novo-culto")
        assert r.status_code == 302 and r.headers["Location"].endswith("/agenda/2031-06-01-2/louvor")
        # Eventos são do dia: ignorados no 2º culto
        c.post("/api/orders/2031-06-01-2", json={"tipo": "Escola Bíblica", "horario_culto": "09:00",
                                                 "eventos": [{"titulo": "Não deveria ficar"}]})
        assert "eventos" not in c.get("/api/orders/2031-06-01-2").get_json()

        day = c.get("/agenda/2031-06-01/admin").get_data(as_text=True)
        assert day.index("Escola Bíblica") < day.index("Culto Dominical")
        assert "/agenda/2031-06-01-2/louvor" in day and "Ensaio do louvor" in day
        # Chave do 2º culto na URL da página do dia mostra o dia inteiro
        assert "Ensaio do louvor" in c.get("/agenda/2031-06-01-2").get_data(as_text=True)

        louvor = c.get("/agenda/2031-06-01-2/louvor").get_data(as_text=True)
        assert 'href="/agenda/2031-06-01/louvor"' in louvor and 'id="deleteCultoBtn"' in louvor
        assert c.get("/agenda/2031-06-01-2/eventos").headers["Location"].endswith("/agenda/2031-06-01/eventos")

        # Excluir o 1º culto mantém os eventos do dia
        assert c.delete("/api/cultos/2031-06-01").status_code == 200
        assert c.get("/api/orders/2031-06-01").get_json() == {
            "eventos": [{"titulo": "Ensaio do louvor", "hora": "16:00", "responsavel": "", "obs": ""}]}
        assert c.delete("/api/cultos/2031-06-01-2").status_code == 200
        assert c.get("/api/orders/2031-06-01-2").status_code == 404
    finally:
        c.delete("/api/orders/2031-06-01")
        c.delete("/api/orders/2031-06-01-2")


def test_agenda_calendars_load_shared_culto_helper(logged_in_client):
    for path in ("/agenda", "/agenda/edit"):
        assert "js/agenda_cultos.js" in logged_in_client.get(path).get_data(as_text=True), path


def test_tipo_culto_outro_keeps_custom_name(logged_in_client):
    import re

    c = logged_in_client
    c.post("/api/orders/2031-07-05", json={"tipo": "Culto de Missões", "horario_culto": "19:00"})
    try:
        for path in ("/order/2031-07-05", "/agenda/2031-07-05/louvor"):
            html = c.get(path).get_data(as_text=True)
            assert '<option value="Outro" selected>' in html, path
            campo = re.search(r'<input[^>]*id="(?:orderType|tipo)Outro"[^>]*>', html).group(0)
            assert 'value="Culto de Missões"' in campo and " hidden" not in campo, path
        # Tipo da lista: "Outro" fechado
        c.post("/api/orders/2031-07-05", json={"tipo": "Culto de Oração", "horario_culto": "19:30"})
        html = c.get("/order/2031-07-05").get_data(as_text=True)
        assert '<option value="Culto de Oração" selected>' in html and 'id="orderTypeOutro"' in html
    finally:
        c.delete("/api/orders/2031-07-05")


def test_view_order_marks_items_done(app, client, logged_in_client):
    import orders_store

    itens = [{"anyText": "Oração"}, {"title": "Hino | Autor", "url": "/lyrics/1"},
             {"isBible": True, "reference": "João 3:16", "title": "📖 João 3:16"}, {"anyText": "Oração"}]
    assert orders_store.item_ids(itens) == ["texto:Oração#1", "url:/lyrics/1#1", "biblia:João 3:16#1", "texto:Oração#2"]
    logged_in_client.post("/api/orders/2031-08-02", json={"tipo": "Culto Dominical", "itens": itens})
    try:
        # Visitante não marca; logado marca, todos veem
        assert client.post("/api/orders/2031-08-02/feitos", json={"item": "texto:Oração#2", "feito": True}).status_code in (302, 401)
        r = logged_in_client.post("/api/orders/2031-08-02/feitos", json={"item": "texto:Oração#2", "feito": True})
        assert r.get_json()["feitos"] == ["texto:Oração#2"]
        assert client.get("/api/orders/2031-08-02/feitos").get_json()["feitos"] == ["texto:Oração#2"]
        html = client.get("/view/order/2031-08-02").get_data(as_text=True)
        assert html.count(" feito\"") == 1 and 'data-item="texto:Oração#2"' in html
        assert 'button type="button" class="item-check"' not in html
        assert 'class="item-check" aria-pressed' in logged_in_client.get("/view/order/2031-08-02").get_data(as_text=True)
        # Editar a ordem não apaga a marcação
        logged_in_client.post("/api/orders/2031-08-02", json={"tipo": "Culto Dominical", "itens": itens[::-1]})
        assert client.get("/api/orders/2031-08-02/feitos").get_json()["feitos"] == ["texto:Oração#2"]
        logged_in_client.post("/api/orders/2031-08-02/feitos", json={"limpar": True})
        assert client.get("/api/orders/2031-08-02/feitos").get_json()["feitos"] == []
    finally:
        logged_in_client.delete("/api/orders/2031-08-02")


def test_items_going_on_screen_are_marked_done(app):
    from datetime import date

    import display_state
    import orders_store
    from blueprints import display

    today = date.today().isoformat()
    itens = [{"title": "Hino | A", "url": "/lyrics/7"},
             {"isBible": True, "reference": "Romanos 10:14-17", "title": "📖 Romanos 10:14-17"},
             {"anyText": "Oração"}, {"title": "Hino | A", "url": "/lyrics/7"}]
    with app.app_context():
        antes = orders_store.get_order(today)
        orders_store.save_order(today, {"tipo": "Culto Dominical", "itens": itens})
    display_state._follows.clear()
    display._ultimo_feito_auto = None
    sock = _operator_socket(app)

    def no_ar(kind, payload):
        sock.emit("stage_content", {"kind": kind, "payload": payload, "label": "x"})
        sock.emit("release_staged_content", {"kind": kind})
        sock.get_received()
        with app.app_context():
            return orders_store.get_feitos(today)

    try:
        assert no_ar("lyrics", {"songId": 7, "sectionIndex": 0, "title": "V1"}) == ["url:/lyrics/7#1"]
        # Outra seção da mesma música não marca a 2ª vez que ela aparece na ordem
        assert no_ar("lyrics", {"songId": 7, "sectionIndex": 1, "title": "Refrão"}) == ["url:/lyrics/7#1"]
        # Versículo dentro da passagem da ordem marca a leitura
        assert no_ar("bible", {"reference": "Romanos 10:15", "text": "..."})[-1] == "biblia:Romanos 10:14-17#1"
        # A música volta depois de outra coisa: agora é a 2ª ocorrência
        assert no_ar("lyrics", {"songId": 7, "sectionIndex": 0, "title": "V1"})[-1] == "url:/lyrics/7#2"
        # Música fora da ordem não marca nada
        assert len(no_ar("lyrics", {"songId": 999, "sectionIndex": 0, "title": "X"})) == 3
    finally:
        sock.disconnect()
        display_state._follows.clear()
        with app.app_context():
            orders_store.save_order(today, {})
            if antes:
                orders_store.save_order(today, antes)


def test_launcher_opens_chosen_screen_and_page(client, logged_in_client):
    padrao = client.get("/download-monitor-launcher/windows").get_data(as_text=True)
    assert "/img" in padrao and "--window-position" not in padrao and "UControl-Monitor" in padrao
    r = client.get("/download-monitor-launcher/windows?tela=publico&x=1930&y=10")
    corpo = r.get_data(as_text=True)
    assert "Tela-Publica" in r.headers["Content-Disposition"]
    assert "/lyrics/display/public" in corpo and "--window-position=1930,10 --start-fullscreen" in corpo
    assert "--window-position=-190,60" in client.get("/download-monitor-launcher/linux?tela=palco&x=-190&y=60").get_data(as_text=True)
    html = logged_in_client.get("/control").get_data(as_text=True)
    assert 'id="modal-datashow"' in html and "js/screen_picker.js" in html
    assert "js/tela_cheia.js" in client.get("/lyrics/display/public").get_data(as_text=True)


def test_every_bible_book_opens_in_every_translation(logged_in_client):
    # ARC/KJA e as estrangeiras usam abreviações em inglês ('jm' = Tiago,
    # 'act' = Atos): antes 17 livros davam "Livro não encontrado" nelas
    from blueprints.bible import load_bible_metadata

    meta = load_bible_metadata()
    falhas = []
    for t in meta["translations"]:
        for book in meta["books"]:
            for path in (f"/bible/{book['abbrev']}/1?translation={t}", f"/bible/control/{book['abbrev']}/1?translation={t}"):
                if logged_in_client.get(path).status_code != 200:
                    falhas.append(path)
    assert falhas == []
    # en_kjv: abreviações em inglês, como ARC/KJA (essas só existem na pasta
    # privada de quem tem o arquivo, ver paths.BIBLES_PRIVATE_DIR)
    assert logged_in_client.get("/bible/control/tg/1?translation=en_kjv").status_code == 200


def test_flash_shows_on_the_page_it_redirects_to(logged_in_client):
    c = logged_in_client
    for _ in range(3):
        r = c.get("/bible/nao-existe/1")
        assert r.status_code == 302
    html = c.get(r.headers["Location"]).get_data(as_text=True)
    # Os 3 avisos viram um toast só na página da Bíblia...
    assert html.count("encontrado!") == 1 and "ucToast" in html  # tojson escreve "n\\u00e3o"
    # ...e não sobram pra aparecer depois em /usuarios
    assert "encontrado!" not in c.get("/usuarios").get_data(as_text=True)


def test_bible_chapter_page_has_arrow_navigation_data(logged_in_client):
    import json
    import re

    html = logged_in_client.get("/bible/tg/1?translation=nbv").get_data(as_text=True)
    dados = json.loads(re.search(r'id="bible-chapter-data" type="application/json">(.*?)</script>', html).group(1))
    assert (dados["prevChapter"], dados["nextChapter"], dados["translation"]) == (None, 2, "nbv")
    assert "setas" in html


def test_hide_button_reaches_bible_screen_and_survives_reload(app, client):
    sock = _operator_socket(app)
    try:
        sock.emit("toggle_lyrics_visibility", {"visible": False})
        sock.get_received()
        # Tela sem login lê o estado ao abrir
        assert client.get("/api/lyrics/visible").get_json() == {"visible": False}
        js = client.get("/static/js/pages/bible_display.js").get_data(as_text=True)
        assert "socket.on('lyrics_visibility_changed'" in js and "/api/lyrics/visible" in js
    finally:
        sock.emit("toggle_lyrics_visibility", {"visible": True})
        sock.disconnect()
    assert client.get("/api/lyrics/visible").get_json() == {"visible": True}


def test_new_content_on_screen_shows_hidden_text_again(app, client):
    import display_state

    display_state._follows.clear()
    sock = _operator_socket(app)
    try:
        sock.emit("toggle_lyrics_visibility", {"visible": False})
        sock.get_received()
        # Letra escondida, aí vai um versículo pro telão: aparece
        sock.emit("stage_content", {"kind": "bible", "payload": {"reference": "João 3:16", "text": "..."}, "label": "x"})
        sock.emit("release_staged_content", {"kind": "bible"})
        eventos = [m for m in sock.get_received() if m["name"] == "lyrics_visibility_changed"]
        assert eventos and eventos[0]["args"][0] == {"visible": True}
        assert client.get("/api/lyrics/visible").get_json() == {"visible": True}
    finally:
        sock.emit("toggle_lyrics_visibility", {"visible": True})
        sock.disconnect()
        display_state._follows.clear()


def test_lyrics_and_bible_follow_together_after_both_confirmed(app):
    import display_state
    from extensions import db
    from models import StagedContent

    display_state._follows.clear()
    import telao
    telao.set_public('clock', '/clock')   # letra em lugar nenhum (testes anteriores)
    telao.set_monitor(None)
    sock = _operator_socket(app)

    def preparar(kind, payload):
        sock.emit("stage_content", {"kind": kind, "payload": payload, "label": "x"})
        sock.get_received()
        with app.app_context():
            return _preparado(kind) is not None   # True = ficou esperando Liberar

    try:
        assert preparar("lyrics", {"songId": 1, "sectionIndex": 0, "title": "V1"})
        sock.emit("release_staged_content", {"kind": "lyrics"})
        # 1ª troca pra Bíblia ainda pede Liberar...
        assert preparar("bible", {"reference": "João 3:16", "text": "..."})
        sock.emit("release_staged_content", {"kind": "bible"})
        sock.get_received()
        # ...depois, voltar pra música e de novo pra Bíblia vai direto
        assert not preparar("lyrics", {"songId": 1, "sectionIndex": 1, "title": "Refrão"})
        assert not preparar("bible", {"reference": "João 3:17", "text": "..."})
        import telao
        aparelho = next(d for d, f in display_state._follows.items() if f["kind"])
        assert telao.build_status(aparelho)["follow_label"] == "Letra e Bíblia"
        # Foto continua pedindo Liberar
        assert preparar("image", {"image_url": "/static/x.jpg"})
        # "parar" volta a pedir pra tudo
        sock.emit("stop_live_follow", {})
        assert preparar("lyrics", {"songId": 1, "sectionIndex": 2, "title": "V2"})
    finally:
        for kind in ("image", "lyrics", "bible"):
            sock.emit("discard_staged_content", {"kind": kind})
        sock.disconnect()
        display_state._follows.clear()


def test_view_song_edit_button_only_for_logged_operator(app, client, logged_in_client):
    """/view/<id> é aberta pros músicos sem login; o Editar só aparece pra
    quem está logado."""
    import songs_store

    with app.app_context():
        songs = songs_store.load_songs()
        song_id = songs_store.get_next_id(songs)
        songs_store.save_songs(songs + [{
            "id": song_id, "title": "Música Editar", "author": "Autor",
            "sections": [{"title": "Verso", "text": ["la la"]}],
        }])
    edit_href = f'href="/edit_song/{song_id}"'
    anon = client.get(f"/view/{song_id}")
    assert anon.status_code == 200 and edit_href not in anon.get_data(as_text=True)
    assert edit_href in logged_in_client.get(f"/view/{song_id}").get_data(as_text=True)


def test_write_routes_require_login(client):
    """Rotas que alteram músicas, a ordem de hoje e o estado das telas
    pediam nada: qualquer um na rede editava ou apagava música."""
    for method, url in [("get", "/edit_song/1"), ("post", "/edit_song/1"), ("post", "/add_song"),
                        ("post", "/delete_song/1"), ("post", "/save"), ("post", "/download_audio"), ("post", "/upload_audio"),
                        ("post", "/save_image_path"), ("post", "/save_display_state"),
                        ("post", "/save_lyrics_state")]:
        resp = getattr(client, method)(url)
        assert resp.status_code == 302 and "/login" in resp.headers["Location"], (method, url)


def test_download_audio_only_deletes_inside_audio_folder(app, logged_in_client, tmp_path, monkeypatch):
    import subprocess

    victim = tmp_path / "importante.db"
    victim.write_text("x")
    calls = []

    class Falhou:
        returncode, stderr = 1, "sem rede no teste"

    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: calls.append(cmd) or Falhou())
    audio_dir = os.path.join(app.static_folder, "audio")
    rel = os.path.relpath(victim, audio_dir)
    resp = logged_in_client.post("/download_audio", json={
        "url": "--exec=touch /tmp/x https://youtu.be/abcdefghijk", "song_id": "../1",
        "old_audio_url": "/static/audio/" + rel,
    })
    assert resp.status_code == 500
    assert victim.exists()  # fora da pasta de áudio: não apaga
    cmd = calls[0]
    assert cmd[-2:] == ["--", "https://www.youtube.com/watch?v=abcdefghijk"]
    assert not any(a.startswith("--exec") for a in cmd)
    assert "/../" not in cmd[cmd.index("-o") + 1]


def test_order_edit_saves_tema_and_horario(app, logged_in_client):
    """/order/<data> manda 'tema' e 'horario'; a rota ignorava os dois."""
    import orders_store

    key = "2031-03-02"
    base = {"tipo": "Culto Dominical", "dirigente": "Ana", "itens": [{"title": "Item"}]}
    assert logged_in_client.post(f"/api/orders/{key}", json={**base, "tema": "Graça", "horario": "18:40"}).status_code == 200
    with app.app_context():
        saved = orders_store.get_order(key)
    assert saved["tema"] == "Graça" and saved["horario"] == "18:40"

    # Editar de novo troca os dois
    logged_in_client.post(f"/api/orders/{key}", json={**base, "tema": "Fé", "horario": "19:00"})
    with app.app_context():
        saved = orders_store.get_order(key)
    assert saved["tema"] == "Fé" and saved["horario"] == "19:00"

    # Quem não manda o campo (ex.: agenda) não apaga o tema
    logged_in_client.post(f"/api/orders/{key}", json=base)
    with app.app_context():
        assert orders_store.get_order(key)["tema"] == "Fé"

    # Apagar o texto do tema apaga do banco
    logged_in_client.post(f"/api/orders/{key}", json={**base, "tema": ""})
    with app.app_context():
        assert "tema" not in orders_store.get_order(key)
    logged_in_client.delete(f"/api/orders/{key}")


def test_new_song_save_and_continue(app, logged_in_client):
    """/new_song tem "Salvar e continuar editando"; /add_song devolve o id
    pra página abrir /edit_song/<id>. A edição não mostra o botão."""
    import songs_store

    assert "btn-salvar-continuar" in logged_in_client.get("/new_song").get_data(as_text=True)
    resp = logged_in_client.post("/add_song", data={
        "title": "Música Continuar", "author": "Autor",
        "sections[]": ["Verso"], "texts[]": ["la la"],
    }).get_json()
    with app.app_context():
        song = songs_store.get_song(resp["id"])
    assert song and song["title"] == "Música Continuar"
    assert "btn-salvar-continuar" not in logged_in_client.get(f"/edit_song/{resp['id']}").get_data(as_text=True)
    logged_in_client.post(f"/delete_song/{resp['id']}")


def test_cifra_club_sem_espaco_de_largura_zero_e_com_recuo():
    """O Cifra Club põe U+200B no começo de cada linha (dentro de <div>s no
    <pre>): a linha de acordes deixava de ser reconhecida e ficava sem cor.
    Tirar o caractere não pode mexer no recuo que posiciona o acorde."""
    from bs4 import BeautifulSoup
    from blueprints.cifras import _extrair_titulo_compositor_cifra
    zw = "\u200b"
    html = ('<pre data-chord-content="true">'
            f'<div>{zw}        <b>Am7</b>  <b>F9/C</b>\n</div>'
            f'<div>{zw}    Nada vai me separar\n</div>'
            f'<div>{zw}[Intro] <b>C</b>  <b>G11/B</b>\n</div></pre>')
    _, _, cifra = _extrair_titulo_compositor_cifra(BeautifulSoup(html, "html.parser"))
    assert zw not in cifra
    assert cifra.split("\n") == ["        Am7  F9/C", "    Nada vai me separar", "[Intro] C  G11/B"]


def test_cifra_club_titulo_e_artista_com_acento():
    """Título e artista vêm do JSON-LD da página (com acento), não do
    endereço ("ministerio-morada" virava "Ministerio Morada")."""
    from bs4 import BeautifulSoup
    from blueprints.cifras import _extrair_artista_cifra, _extrair_titulo_compositor_cifra
    html = """<html><head>
    <script type="application/ld+json">{"@type": ["MusicRecording", "Article"],
      "name": "Ministério Morada - Para Onde Eu Irei?",
      "byArtist": {"@type": "MusicGroup", "name": "Ministério Morada"}}</script>
    <script type="application/ld+json">{"@type": "MusicComposition",
      "name": "Para Onde Eu Irei?", "composer": [{"@type": "Person", "name": "João Sá"}]}</script>
    </head><body><pre data-chord-content="true">C  G</pre></body></html>"""
    soup = BeautifulSoup(html, 'html.parser')
    titulo, compositor, _ = _extrair_titulo_compositor_cifra(soup)
    assert titulo == "Para Onde Eu Irei?"
    assert compositor == "João Sá"
    assert _extrair_artista_cifra(soup) == "Ministério Morada"

    # Sem MusicRecording: usa o 3º item da trilha (BreadcrumbList)
    so_trilha = BeautifulSoup("""<script type="application/ld+json">{"@type": "BreadcrumbList",
      "itemListElement": [{"position": 1, "name": "Início"}, {"position": 2, "name": "Gospel"},
      {"position": 3, "name": "Diante do Trono"}]}</script>""", 'html.parser')
    assert _extrair_artista_cifra(so_trilha) == "Diante do Trono"
    assert _extrair_artista_cifra(BeautifulSoup("<p>nada</p>", 'html.parser')) is None


def test_song_crud_does_not_load_every_song(app, logged_in_client, monkeypatch):
    """Criar, abrir, editar, salvar partitura e excluir mexem só na música
    em questão — load_songs()/save_songs() da lista inteira custavam ~2 s
    por Salvar no Pi, com o servidor parado pra todo mundo nesse tempo."""
    import songs_store

    def proibido(*a, **k):
        raise AssertionError("carregou/gravou todas as músicas")
    import blueprints.songs as rotas
    monkeypatch.setattr(songs_store, "load_songs", proibido)
    monkeypatch.setattr(songs_store, "save_songs", proibido)
    monkeypatch.setattr(rotas, "load_songs", proibido)

    with app.app_context():
        outra = songs_store.next_song_id()
        songs_store.save_song({"id": outra, "title": "Outra", "author": "X",
                               "sections": [{"title": "V", "text": ["intacta"]}]})

    song_id = logged_in_client.post("/add_song", data={
        "title": "Uma Só", "author": "Autor", "sections[]": ["Verso"], "texts[]": ["la la"],
    }).get_json()["id"]
    assert song_id == outra + 1
    assert logged_in_client.get(f"/edit_song/{song_id}").status_code == 200
    resp = logged_in_client.post(f"/edit_song/{song_id}", data={
        "title": "Uma Só (editada)", "author": "Autor",
        "sections[]": ["Refrão"], "texts[]": ["novo texto"],
    })
    assert resp.get_json()["message"] == "Música editada com sucesso!"
    assert logged_in_client.post(f"/api/save_sheet/{song_id}", json={"id": 7, "measures": []}).status_code == 200
    assert logged_in_client.get(f"/sheet_editor/{song_id}").status_code == 200

    with app.app_context():
        song = songs_store.get_song(song_id)
        assert song["title"] == "Uma Só (editada)"
        assert song["sections"] == [{"title": "Refrão", "text": ["novo texto"]}]
        assert [sh["id"] for sh in song["sheet_data"]] == [7]
        assert songs_store.get_song(outra)["sections"] == [{"title": "V", "text": ["intacta"]}]

    logged_in_client.post(f"/delete_song/{song_id}")
    with app.app_context():
        assert songs_store.get_song(song_id) is None
        assert songs_store.get_song(outra) is not None
        songs_store.delete_song(outra)


def test_sheet_marks_round_trip(app):
    """Sinais de repetição (ritornelo, casas, D.C./D.S.) ficam na coluna
    sheet_data.marks e voltam iguais; partitura sem repetição continua sem
    a chave preenchida (None), igual a antes."""
    import songs_store
    marks = {"0": {"start": True}, "1": {"volta": "1", "end": True}, "2": {"volta": "2"}, "3": {"jump": "DC_AL_FINE"}}
    nota = {"pitch": "C4", "duration": "w", "dotted": False, "accidental": "", "rest": False}
    with app.app_context():
        sid = songs_store.next_song_id()
        songs_store.save_song({"id": sid, "title": "Rep", "author": "X", "sections": [],
                               "sheet_data": [{"id": 1, "clef": "treble", "keySig": "C", "timeSig": "4/4",
                                               "measures": [[nota]] * 4, "ties": [], "chords": [], "marks": marks},
                                              {"id": 2, "clef": "treble", "keySig": "C", "timeSig": "4/4",
                                               "measures": [[nota]], "ties": [], "chords": [], "marks": {}}]})
        sheets = songs_store.get_song(sid)["sheet_data"]
        assert sheets[0]["marks"] == marks
        assert sheets[1]["marks"] is None
        songs_store.delete_song(sid)


import pytest  # noqa: E402  (importorskip nos testes de upload abaixo)


def _upload(client, nome, dados, folder=None):
    data = {"images": (dados, nome)}
    if folder:
        data["folder"] = folder
    return client.post("/upload", data=data, content_type="multipart/form-data")


def test_upload_phone_photo_is_rotated_by_exif(logged_in_client, tmp_path, monkeypatch):
    """Foto de celular em pé vem deitada + EXIF orientação 6; o telão
    precisa dela em pé (antes ficava deitada: o EXIF era descartado)."""
    import io
    from PIL import Image

    (tmp_path / "static" / "imagens").mkdir(parents=True)
    monkeypatch.chdir(tmp_path)
    buf = io.BytesIO()
    exif = Image.Exif()
    exif[0x0112] = 6
    Image.new("RGB", (400, 300), "blue").save(buf, format="JPEG", exif=exif)
    buf.seek(0)

    resp = _upload(logged_in_client, "foto.jpg", buf)
    assert resp.status_code == 200
    with Image.open(tmp_path / "static" / "imagens" / "foto.jpg") as img:
        assert img.size == (300, 400)


def test_upload_heic_and_webp_become_visible_images(logged_in_client, tmp_path, monkeypatch):
    import io
    from PIL import Image
    pytest.importorskip("pillow_heif")

    (tmp_path / "static" / "imagens").mkdir(parents=True)
    monkeypatch.chdir(tmp_path)
    heic = io.BytesIO()
    Image.new("RGB", (64, 48), "green").save(heic, format="HEIF")
    heic.seek(0)
    webp = io.BytesIO()
    Image.new("RGB", (64, 48), "purple").save(webp, format="WEBP")
    webp.seek(0)

    assert _upload(logged_in_client, "IMG_0001.HEIC", heic).get_json()["saved_files"] == ["IMG_0001.jpg"]
    assert _upload(logged_in_client, "banner.webp", webp).get_json()["saved_files"] == ["banner.jpg"]
    urls = {f["url"] for f in logged_in_client.get("/lista-fotos").get_json()["fotos"]}
    assert urls == {"/static/imagens/IMG_0001.jpg", "/static/imagens/banner.jpg"}


def test_upload_unreadable_file_returns_clear_error(logged_in_client, tmp_path, monkeypatch):
    import io

    (tmp_path / "static" / "imagens").mkdir(parents=True)
    monkeypatch.chdir(tmp_path)
    resp = _upload(logged_in_client, "planilha.xlsx", io.BytesIO(b"isto nao e imagem"))
    assert resp.status_code == 400
    assert "formato não reconhecido" in resp.get_json()["message"]


def test_upload_pptx_converts_slides_in_background(logged_in_client, tmp_path, monkeypatch):
    import io
    import time
    from blueprints import gallery
    pptx = pytest.importorskip("pptx")
    if not gallery._find_libreoffice():
        pytest.skip("LibreOffice não instalado")

    (tmp_path / "static" / "imagens" / "Avisos").mkdir(parents=True)
    monkeypatch.chdir(tmp_path)
    # Sem /usr/bin no PATH, como no serviço do Pi
    monkeypatch.setenv("PATH", "/nao/existe")
    pres = pptx.Presentation()
    for titulo in ("Bem-vindos", "Oração"):
        pres.slides.add_slide(pres.slide_layouts[0]).shapes.title.text = titulo
    buf = io.BytesIO()
    pres.save(buf)
    buf.seek(0)

    resp = _upload(logged_in_client, "Avisos do culto.pptx", buf, folder="Avisos")
    assert resp.status_code == 200
    assert resp.get_json()["converting"] == ["Avisos_do_culto.pptx"]

    pasta = tmp_path / "static" / "imagens" / "Avisos"
    for _ in range(240):
        if len(list(pasta.glob("Avisos_do_culto_slide-*.jpg"))) == 2:
            break
        time.sleep(0.5)
    assert sorted(p.name for p in pasta.iterdir()) == [
        "Avisos_do_culto_slide-0001.jpg", "Avisos_do_culto_slide-0002.jpg"]


def _pptx_com_videos(tmp_path, videos):
    """PowerPoint com um slide por item de `videos`: None = sem vídeo,
    ('arquivo', oculto) = vídeo inserido (oculto=True esconde o slide)."""
    import io
    from PIL import Image
    pptx = pytest.importorskip("pptx")
    from pptx.util import Inches

    poster = tmp_path / "poster.png"
    Image.new("RGB", (32, 18), "black").save(poster)
    pres = pptx.Presentation()
    for i, item in enumerate(videos, 1):
        slide = pres.slides.add_slide(pres.slide_layouts[5])
        slide.shapes.title.text = f"Slide {i}"
        if item:
            arquivo, oculto = item
            slide.shapes.add_movie(str(arquivo), Inches(1), Inches(2), Inches(4), Inches(3),
                                   poster_frame_image=str(poster),
                                   mime_type="video/x-ms-wmv" if str(arquivo).endswith(".wmv") else "video/mp4")
            if oculto:
                slide._element.set("show", "0")
    buf = io.BytesIO()
    pres.save(buf)
    buf.seek(0)
    return buf


def test_pptx_videos_mapped_to_exported_page(tmp_path):
    """Vídeo vai pro número da página no PDF (slides ocultos não contam)."""
    from blueprints import gallery

    a, b, c = tmp_path / "a.mp4", tmp_path / "b.mp4", tmp_path / "c.wmv"
    for f in (a, b, c):
        f.write_bytes(b"\x00\x00\x00\x18ftypmp42" + f.name.encode())
    buf = _pptx_com_videos(tmp_path, [None, (a, False), (b, True), (c, False)])
    path = tmp_path / "p.pptx"
    path.write_bytes(buf.read())

    mapa = gallery._pptx_videos_by_slide(str(path))
    assert [(pagina, [m.rsplit(".", 1)[1] for m in midias]) for pagina, midias in mapa] == [(2, ["mp4"]), (3, ["wmv"])]

    destino = tmp_path / "out"
    destino.mkdir()
    import os
    env = dict(os.environ, PATH="/nao/existe")  # sem ffmpeg: o WMV fica de fora, o MP4 vai
    salvos = gallery._extract_pptx_videos(str(path), str(tmp_path), str(destino), "Avisos", env)
    assert salvos == ["Avisos_slide-0002v1.mp4"]
    assert (destino / "Avisos_slide-0002v1.mp4").read_bytes().endswith(b"a.mp4")


def test_monitor_split_pane_matches_content_kind():
    import telao
    telao.set_monitor_split("/img", "/lyrics/display")
    try:
        assert telao.monitor_split_pane("/static/imagens/a.jpg") == "url1"
        assert telao.monitor_split_pane("/static/imagens/v.mp4") == "url1"
        assert telao.monitor_split_pane("/lyrics/display?song_id=1&section=2&host=monitor") == "url2"
        assert telao.monitor_split_pane("/clock") is None       # nenhum lado mostra relógio
        telao.set_monitor_split("/lyrics/display/public", "/clock")
        assert telao.monitor_split_pane("/lyrics/display?song_id=1&section=0") == "url1"
        assert telao.monitor_split_pane("/static/imagens/a.jpg") is None
    finally:
        telao.set_monitor(None)
    assert telao.monitor_split_pane("/static/imagens/a.jpg") is None  # sem divisão


def test_split_monitor_keeps_split_when_content_changes(app):
    """Monitor dividido (foto + cifra): seção nova e foto nova vão pro lado
    certo e a divisão continua — em "Só monitor" a seção ia por
    display_monitor_content e trocava o monitor inteiro pela cifra."""
    import telao
    monitor = ucontrol_main.socketio.test_client(app)  # tela, sem login
    monitor.emit("identify", {"role": "monitor"})
    op = _operator_socket(app)
    try:
        op.emit("set_display_mode", {"exclude_monitor": False, "monitor_only": True})
        op.emit("show_monitor_two_urls", {"url1": "/img", "url2": "/lyrics/display"})
        monitor.get_received()

        op.emit("stage_content", {"kind": "lyrics", "label": "Coro",
                                  "payload": {"songId": 1, "sectionIndex": 2, "title": "Coro", "text": "x", "type": "text"}})
        op.emit("release_staged_content", {"kind": "lyrics"})
        names = [m["name"] for m in monitor.get_received()]
        assert "update_lyrics" in names and "display_monitor_content" not in names
        assert telao._monitor["kind"] == "split"

        op.emit("show_monitor_content", {"url": "/static/imagens/foto.jpg"})
        got = [(m["name"], m["args"][0]) for m in monitor.get_received()]
        assert ("display_image", {"image_url": "/static/imagens/foto.jpg"}) in got
        assert not any(n == "display_monitor_content" for n, _ in got)
        assert telao._monitor["kind"] == "split"

        # "Os dois": foto liberada também mantém a divisão
        op.emit("set_display_mode", {"exclude_monitor": False, "monitor_only": False})
        op.emit("show_image", {"image_url": "/static/imagens/outra.jpg"})
        assert telao._monitor["kind"] == "split"
        # Fonte em tela cheia (relógio) continua saindo da divisão
        op.emit("show_image", {"image_url": "/clock"})
        assert telao._monitor is None
    finally:
        op.emit("set_display_mode", {"exclude_monitor": False, "monitor_only": False})
        op.emit("stop_live_follow", {})
        telao.set_monitor(None)
        op.disconnect()
        monitor.disconnect()


def test_split_monitor_only_mode_skips_release_for_visible_kinds(app):
    """Só monitor + monitor dividido (foto + cifra): alternar entre seção e
    foto não pede Liberar — os dois já estão na tela. Em "Os dois" pede."""
    import telao
    from models import StagedContent
    monitor = ucontrol_main.socketio.test_client(app)
    monitor.emit("identify", {"role": "monitor"})
    op = _operator_socket(app)
    secao = {"kind": "lyrics", "label": "Coro",
             "payload": {"songId": 1, "sectionIndex": 1, "title": "Coro", "text": "x", "type": "text"}}
    foto = {"kind": "image", "label": "Foto", "payload": {"image_url": "/static/imagens/foto.jpg"}}
    try:
        op.emit("stop_live_follow", {})
        import display_state
        display_state._follows.clear()   # só limpa; o "parar" é testado à parte
        op.emit("set_display_mode", {"exclude_monitor": False, "monitor_only": True})
        op.emit("show_monitor_two_urls", {"url1": "/img", "url2": "/lyrics/display"})
        monitor.get_received()
        for item, evento in ((secao, "update_lyrics"), (foto, "display_image"), (secao, "update_lyrics")):
            op.emit("stage_content", item)
            assert evento in [m["name"] for m in monitor.get_received()]
            with app.app_context():
                assert _preparado(item["kind"]) is None
        # Bíblia não tem lado aqui (e iria pro público): continua pedindo
        op.emit("stage_content", {"kind": "bible", "label": "João 3:16", "payload": {"reference": "João 3:16", "text": "x"}})
        with app.app_context():
            assert _preparado("bible") is not None

        # "Os dois": a foto já está no lado da galeria — vai direto pra lá
        # (regra "onde a foto já está", _foto_onde_a_foto_esta)
        op.emit("set_display_mode", {"exclude_monitor": False, "monitor_only": False})
        monitor.get_received()
        op.emit("stage_content", {**foto, "payload": {"image_url": "/static/imagens/outra.jpg"}})
        with app.app_context():
            assert _preparado("image") is None
        assert telao._monitor["kind"] == "split"
    finally:
        op.emit("discard_staged_content", {"kind": "image"})
        op.emit("discard_staged_content", {"kind": "bible"})
        op.emit("set_display_mode", {"exclude_monitor": False, "monitor_only": False})
        op.emit("stop_live_follow", {})
        telao.set_monitor(None)
        op.disconnect()
        monitor.disconnect()


def test_public_only_mode_still_moves_lyrics_already_on_monitor(app):
    """Só público: se o monitor já mostra a cifra, a seção nova vai pra ele
    também; se mostra outra coisa (foto), continua congelado."""
    import destinos
    destinos._seguindo['monitor'] = True   # palco segue a passagem (o padrão)
    import telao
    monitor = ucontrol_main.socketio.test_client(app)
    monitor.emit("identify", {"role": "monitor"})
    op = _operator_socket(app)
    secao = lambda i: {"kind": "lyrics", "label": "Coro", "payload": {
        "songId": 1, "sectionIndex": i, "title": f"S{i}", "text": "x", "type": "text"}}
    try:
        op.emit("stop_live_follow", {})
        op.emit("set_display_mode", {"exclude_monitor": False, "monitor_only": False})
        op.emit("stage_content", secao(0))
        op.emit("release_staged_content", {"kind": "lyrics"})
        op.emit("set_display_mode", {"exclude_monitor": True, "monitor_only": False})
        monitor.get_received()

        op.emit("stage_content", secao(1))
        op.emit("release_staged_content", {"kind": "lyrics"})
        titulos = [m["args"][0]["title"] for m in monitor.get_received() if m["name"] == "update_lyrics"]
        assert titulos == ["S1"]

        # Monitor com foto (só monitor), depois Só público: fica congelado
        op.emit("set_display_mode", {"exclude_monitor": False, "monitor_only": True})
        op.emit("show_monitor_content", {"url": "/static/imagens/foto.jpg"})
        op.emit("set_display_mode", {"exclude_monitor": True, "monitor_only": False})
        monitor.get_received()
        op.emit("stage_content", secao(2))
        op.emit("release_staged_content", {"kind": "lyrics"})
        assert not [m for m in monitor.get_received() if m["name"] == "update_lyrics"]
        assert telao._monitor["kind"] == "photo"
    finally:
        op.emit("set_display_mode", {"exclude_monitor": False, "monitor_only": False})
        op.emit("stop_live_follow", {})
        telao.set_monitor(None)
        op.disconnect()
        monitor.disconnect()


def test_section_change_goes_where_lyrics_are_shown(app):
    """Seção nova vai direto pra onde a letra já está, não importa o modo:
    público com foto + monitor com a letra = muda só no monitor, a foto
    fica no público. Letra em lugar nenhum = pede Liberar."""
    import destinos
    destinos._seguindo['monitor'] = True   # palco segue a passagem (o padrão)
    import display_state
    import telao
    from models import StagedContent
    monitor = ucontrol_main.socketio.test_client(app)
    monitor.emit("identify", {"role": "monitor"})
    publico = ucontrol_main.socketio.test_client(app)
    publico.emit("identify", {"role": "public"})
    op = _operator_socket(app)
    secao = lambda i: {"kind": "lyrics", "label": "Coro", "payload": {
        "songId": 1, "sectionIndex": i, "title": f"S{i}", "text": "x", "type": "text"}}
    def recebeu(cli):
        return [m["args"][0]["title"] for m in cli.get_received() if m["name"] == "update_lyrics"]
    def pendente():
        with app.app_context():
            return _preparado("lyrics") is not None
    try:
        op.emit("stop_live_follow", {})
        op.emit("set_display_mode", {"exclude_monitor": False, "monitor_only": False})
        telao.set_public('clock', '/clock')
        telao.set_monitor(None)
        # Letra em lugar nenhum: pede Liberar
        op.emit("stage_content", secao(0))
        assert pendente()
        op.emit("release_staged_content", {"kind": "lyrics"})   # Os dois: público e monitor
        monitor.get_received(); publico.get_received()

        # Monitor dividido (letra + URL) e público com a letra: muda nos dois
        op.emit("show_monitor_two_urls", {"url1": "/lyrics/display", "url2": "https://exemplo.org"})
        op.emit("stage_content", secao(1))
        assert not pendente() and recebeu(monitor) == ["S1"] and recebeu(publico) == ["S1"]

        # Público passa pra foto (Só público); monitor segue com a letra
        op.emit("set_display_mode", {"exclude_monitor": True, "monitor_only": False})
        op.emit("show_image", {"image_url": "/static/imagens/foto.jpg", "exclude_monitor": True})
        monitor.get_received(); publico.get_received()
        for modo in ({"exclude_monitor": False, "monitor_only": False},
                     {"exclude_monitor": True, "monitor_only": False},
                     {"exclude_monitor": False, "monitor_only": True}):
            op.emit("set_display_mode", modo)
            op.emit("stage_content", secao(2))
            assert not pendente()
            assert recebeu(monitor) == ["S2"] and recebeu(publico) == []   # foto fica no público
            assert telao.build_status()["live"]["kind"] == "photo"

        # "parar" da barrinha: volta a pedir Liberar
        op.emit("stop_live_follow", {})
        op.emit("stage_content", secao(3))
        assert pendente()
    finally:
        op.emit("discard_staged_content", {"kind": "lyrics"})
        op.emit("set_display_mode", {"exclude_monitor": False, "monitor_only": False})
        op.emit("stop_live_follow", {})
        display_state._follows.clear()
        telao.set_monitor(None)
        for c in (op, monitor, publico):
            c.disconnect()


def test_photo_goes_where_photos_are_shown(app):
    """Foto nova vai direto pra onde já tem foto: público com foto e
    monitor com a letra = só o público muda; monitor com foto e público
    com a letra = só o monitor. "Só público" mantém o monitor congelado.
    Foto em lugar nenhum = pede Liberar."""
    import display_state
    import telao
    from models import StagedContent
    monitor = ucontrol_main.socketio.test_client(app)
    monitor.emit("identify", {"role": "monitor"})
    publico = ucontrol_main.socketio.test_client(app)
    publico.emit("identify", {"role": "public"})
    op = _operator_socket(app)
    foto = lambda n: {"kind": "image", "label": "Foto", "payload": {"image_url": f"/static/imagens/{n}.jpg"}}
    def fotos(cli):
        return [m["args"][0].get("image_url") or m["args"][0].get("url") for m in cli.get_received()
                if m["name"] in ("display_image", "display_monitor_content")]
    def pendente():
        with app.app_context():
            return _preparado("image") is not None
    def modo(m):
        op.emit("set_display_mode", {"exclude_monitor": m == "public", "monitor_only": m == "monitor"})
    try:
        display_state._follows.clear()
        display_state._follows.clear()
        modo("all")
        telao.set_public('clock', '/clock')
        telao.set_monitor(None)
        op.emit("stage_content", foto("a"))
        assert pendente()                                  # foto em lugar nenhum
        op.emit("discard_staged_content", {"kind": "image"})

        # Público com foto, monitor com a letra (só monitor)
        telao.set_public('photo', '/static/imagens/a.jpg')
        telao.set_monitor('cifra', '/lyrics/display?song_id=1&section=0&host=monitor')
        display_state._follows.clear()
        monitor.get_received(); publico.get_received()
        for m in ("all", "public"):
            modo(m)
            op.emit("stage_content", foto("b"))
            assert not pendente()
            assert fotos(publico) == ["/static/imagens/b.jpg"] and fotos(monitor) == []
            assert telao._monitor["kind"] == "cifra"
        # "Só monitor" não mexe no telão (dois PCs: o do palco não troca a
        # foto do público) — aqui a foto não tem onde ir, então pede Liberar
        modo("monitor")
        op.emit("stage_content", foto("b"))
        assert pendente() and fotos(publico) == [] and fotos(monitor) == []
        op.emit("discard_staged_content", {"kind": "image"})

        # Monitor com foto, público com a letra
        telao.set_public('lyrics', '/lyrics/display/public')
        telao.set_monitor('photo', '/static/imagens/m.jpg')
        monitor.get_received(); publico.get_received()
        for m in ("all", "monitor"):
            modo(m)
            op.emit("stage_content", foto("c"))
            assert not pendente()
            assert fotos(monitor) == ["/static/imagens/c.jpg"] and fotos(publico) == []
            assert telao.build_status()["live"]["kind"] == "lyrics"
        # "Só público": monitor congelado pras fotos → aqui a foto não tem
        # onde ir, então pede Liberar
        modo("public")
        op.emit("stage_content", foto("d"))
        assert pendente() and fotos(monitor) == []
    finally:
        op.emit("discard_staged_content", {"kind": "image"})
        modo("all")
        display_state._follows.clear()
        telao.set_monitor(None)
        for c in (op, monitor, publico):
            c.disconnect()


def test_bible_goes_only_where_released(app):
    """Versículo: cifra no monitor não vira Bíblia; com Liberar em "Os
    dois" o monitor passa pra Bíblia e os próximos versículos seguem lá.
    "Só público" não mexe no monitor; foto do público não é trocada."""
    import display_state
    import telao
    from models import StagedContent
    monitor = ucontrol_main.socketio.test_client(app)
    monitor.emit("identify", {"role": "monitor"})
    publico = ucontrol_main.socketio.test_client(app)
    publico.emit("identify", {"role": "public"})
    op = _operator_socket(app)
    ver = lambda v: {"kind": "bible", "label": f"João 3:{v}", "payload": {"reference": f"João 3:{v}", "text": "x"}}
    refs = lambda cli: [m["args"][0]["reference"] for m in cli.get_received() if m["name"] == "update_bible"]
    abriu = lambda cli: [m["args"][0]["url"] for m in cli.get_received() if m["name"] == "display_monitor_content"]
    def pendente():
        with app.app_context():
            return _preparado("bible") is not None
    def modo(m):
        op.emit("set_display_mode", {"exclude_monitor": m == "public", "monitor_only": m == "monitor"})
    try:
        display_state._follows.clear()
        display_state._follows.clear()
        display_state._last_bible_payload_monitor = None
        modo("all")
        # Público na letra, monitor com a cifra própria
        telao.set_public('lyrics', '/lyrics/display/public')
        telao.set_monitor('cifra', '/lyrics/display?song_id=1&section=0&host=monitor')
        op.emit("stage_content", ver(16))
        assert pendente()                       # 1ª troca música → leitura pede Liberar
        # "Só público": vai só pro público, cifra fica no monitor
        modo("public")
        monitor.get_received(); publico.get_received()
        op.emit("release_staged_content", {"kind": "bible"})
        assert refs(publico) == ["João 3:16"] and refs(monitor) == []
        assert telao._monitor["kind"] == "cifra"
        # Próximo versículo: direto, só no público (cifra continua)
        modo("all")
        op.emit("stage_content", ver(17))
        assert not pendente() and refs(publico) == ["João 3:17"] and refs(monitor) == []

        # Liberar com o monitor incluído ("Os dois"): o monitor abre a Bíblia
        telao.set_public('photo', '/static/imagens/a.jpg')
        display_state._follows.clear()
        op.emit("stage_content", ver(18))
        assert pendente()                       # Bíblia em lugar nenhum
        monitor.get_received(); publico.get_received()
        op.emit("release_staged_content", {"kind": "bible"})
        msgs = monitor.get_received()
        assert any(m["name"] == "display_monitor_content" and m["args"][0]["url"] == "/bible/display" for m in msgs)
        assert refs(publico) == ["João 3:18"]
        assert telao.monitor_mostra_biblia()

        # Público passa pra foto ("Só público"); versículo novo só no monitor
        op.emit("show_image", {"image_url": "/static/imagens/b.jpg", "exclude_monitor": True})
        monitor.get_received(); publico.get_received()
        op.emit("stage_content", ver(19))
        assert not pendente() and refs(monitor) == ["João 3:19"] and refs(publico) == []
        assert telao.build_status()["live"]["kind"] == "photo"
        assert ucontrol_main.app.test_client().get("/api/bible/current?host=monitor").get_json()["reference"] == "João 3:19"

        # Volta pra música no público ("Os dois"): o monitor sai da Bíblia
        # e volta pra cifra
        telao.set_public('lyrics', '/lyrics/display/public')
        monitor.get_received()
        op.emit("stage_content", {"kind": "lyrics", "label": "Coro", "payload": {
            "songId": 1, "sectionIndex": 3, "title": "Coro", "text": "x", "type": "text"}})
        urls = [m["args"][0]["url"] for m in monitor.get_received() if m["name"] == "display_monitor_content"]
        assert urls == ["/lyrics/display?song_id=1&section=3&host=monitor"]
        assert telao._monitor["kind"] == "cifra"
    finally:
        op.emit("discard_staged_content", {"kind": "bible"})
        modo("all")
        display_state._follows.clear()
        telao.set_monitor(None)
        for c in (op, monitor, publico):
            c.disconnect()


def test_cifra_import_only_fetches_cifra_club(app, client, logged_in_client, monkeypatch):
    """/cifra e /cifra_com_video buscavam QUALQUER endereço, sem login:
    dava pra usar o Pi pra acessar a rede interna. Agora exigem login,
    só aceitam cifraclub.com.br e conferem o redirecionamento."""
    import requests
    pedidos = []

    class Resp:
        def __init__(self, status=200, location=None,
                     text='<html><pre data-chord-content="true">G  D\nLetra</pre></html>'):
            self.status_code, self.text = status, text
            self.headers = {"Location": location} if location else {}
            self.is_redirect = location is not None

    respostas = {}
    def fake_get(url, **kw):
        pedidos.append(url)
        assert kw.get("timeout") and kw.get("allow_redirects") is False
        return respostas.get(url, Resp())
    monkeypatch.setattr(requests, "get", fake_get)

    assert client.get("/cifra?url=https://www.cifraclub.com.br/x/y/").status_code in (302, 401)  # exige login
    for rota in ("/cifra", "/cifra_com_video"):
        for ruim in ("http://192.168.0.1/", "http://127.0.0.1:8585/", "https://cifraclub.com.br.evil.com/",
                     "file:///etc/passwd", "https://user@www.cifraclub.com.br/", "https://www.cifraclub.com.br:8080/"):
            assert logged_in_client.get(rota, query_string={"url": ruim}).status_code == 400, (rota, ruim)
    assert pedidos == []    # nada disso foi buscado

    assert logged_in_client.get("/cifra_com_video", query_string={"url": "https://www.cifraclub.com.br/a/b/"}).status_code == 200
    assert logged_in_client.get("/cifra", query_string={"url": "https://m.cifraclub.com.br/a/b/"}).status_code == 200

    # Redirecionamento pra fora do Cifra Club é barrado (sem buscar o destino)
    pedidos.clear()
    respostas["https://www.cifraclub.com.br/r/"] = Resp(301, "http://10.0.0.1/admin")
    assert logged_in_client.get("/cifra", query_string={"url": "https://www.cifraclub.com.br/r/"}).status_code == 400
    assert pedidos == ["https://www.cifraclub.com.br/r/"]


def test_cifra_club_recusando_vira_erro_claro(logged_in_client, monkeypatch):
    """O Cifra Club recusa pedidos que não vêm de navegador em algumas
    conexões (403 no Windows, e no Pi não). Antes a página de bloqueio
    era lida como música e voltava "Cifra não encontrada" com 200."""
    import requests

    class Resp:
        is_redirect, headers = False, {}
        def __init__(self, status, text):
            self.status_code, self.text = status, text

    for resp in (Resp(403, "<html>Forbidden</html>"), Resp(200, "<html><h1>Outra coisa</h1></html>")):
        monkeypatch.setattr(requests, "get", lambda url, **kw: resp)
        r = logged_in_client.get("/cifra_com_video", query_string={"url": "https://www.cifraclub.com.br/a/b/"})
        assert r.status_code == 502
        assert "copie a cifra e cole" in r.get_json()["error"]
        r = logged_in_client.get("/cifra", query_string={"url": "https://www.cifraclub.com.br/a/b/"})
        assert r.status_code == 502


def test_limpar_route_removed(client):
    assert client.get("/limpar").status_code == 404


def test_image_zoom_survives_screen_reload(app, client):
    """Zoom da foto fica guardado no servidor: a tela que recarrega pede em
    /api/image-zoom e reaplica. Outra foto na tela apaga o zoom."""
    import display_state
    op = _operator_socket(app)
    try:
        display_state._image_zoom = None
        op.emit("show_image", {"image_url": "/static/imagens/a.jpg"})
        op.emit("show_image_zoom", {"image_url": "/static/imagens/a.jpg", "zoom": 2, "pan": {"x": 10, "y": -5}})
        z = client.get("/api/image-zoom").get_json()   # tela sem login
        assert z["image_url"] == "/static/imagens/a.jpg" and z["zoom"] == 2 and z["pan"] == {"x": 10, "y": -5}
        # O zoom vem JUNTO com a foto em tudo que diz à tela o que mostrar —
        # a tela já desenha com zoom (sem a foto normal antes)
        assert client.get("/last_image").get_json()["zoom"]["zoom"] == 2
        assert client.get("/api/current-display").get_json()["zoom"]["zoom"] == 2
        # Depois de reiniciar o servidor o "modo atual" em memória some e a
        # foto vem do banco (DisplayState) — o zoom tem que vir junto também
        import time as _t
        modo, cache = display_state._current_display_mode, dict(display_state._display_state_cache)
        display_state._current_display_mode = None
        display_state._display_state_cache['data'] = None
        _t.sleep(0.3)   # gravação do DisplayState roda numa thread
        try:
            for rota in ("/api/current-display", "/get_display_state", "/last_image"):
                r = client.get(rota).get_json()
                assert r.get("zoom", {}).get("zoom") == 2, (rota, r)
        finally:
            display_state._current_display_mode = modo
            display_state._display_state_cache.update(cache)
        op.get_received()
        op.emit("show_image", {"image_url": "/static/imagens/a.jpg?t=123"})   # mesma foto de novo
        enviado = [m["args"][0] for m in op.get_received() if m["name"] == "display_image"]
        assert enviado and enviado[-1]["zoom"]["zoom"] == 2
        assert client.get("/api/image-zoom").get_json()["zoom"] == 2
        op.emit("show_image", {"image_url": "/static/imagens/b.jpg"})         # outra foto
        assert client.get("/api/image-zoom").get_json() == {}
        assert "zoom" not in client.get("/last_image").get_json()
    finally:
        display_state._image_zoom = None
        op.disconnect()


def test_data_dir_keeps_state_out_of_code_folder(tmp_path):
    """UCONTROL_DATA_DIR (instalação Windows, ver paths.py): banco, mídia e
    QR codes vão pra pasta de dados, servidos nas mesmas URLs /static/...
    Roda num processo à parte porque paths.py lê a variável na importação."""
    import subprocess
    import sys

    script = (
        "import os, main\n"
        "d = os.environ['UCONTROL_DATA_DIR']\n"
        "open(os.path.join(d, 'imagens', 'x.png'), 'wb').write(b'png')\n"
        "c = main.app.test_client()\n"
        "assert c.get('/static/imagens/x.png').data == b'png'\n"
        "assert c.get('/static/imagens/../instance/secret_key').status_code == 404\n"
        "assert c.get('/static/qrcodes/control_qr_code.png').status_code == 200\n"
        "assert c.get('/static/js/telao_bar.js').status_code == 200\n"
        "assert c.get('/imagens').get_json() == ['/static/imagens/x.png']\n"
        "assert main.app.instance_path == os.path.join(d, 'instance')\n"
        "from blueprints.bible import load_bible_metadata\n"
        "assert load_bible_metadata()['books']\n"
    )
    env = {k: v for k, v in os.environ.items() if k != "UCONTROL_TESTING"}
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env.update(UCONTROL_DATA_DIR=str(tmp_path), UCONTROL_NO_BROWSER="1", PYTHONPATH=root)
    # cwd fora do código: o atalho do Windows não abre na pasta do programa
    result = subprocess.run([sys.executable, "-c", script], cwd=tmp_path, env=env,
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr[-2000:]
    assert (tmp_path / "instance" / "secret_key").exists()


def test_first_run_creates_first_user_only_once(app):
    """Instalação nova não tem usuário e /register não existe mais: a tela
    de login oferece criar o primeiro, e só enquanto não houver nenhum."""
    with app.app_context():
        User.query.delete()
        ucontrol_main.db.session.commit()
    try:
        c = app.test_client()
        assert "Repita a senha" in c.get("/login").get_data(as_text=True)

        c.post("/primeiro-acesso", data={"username": "op", "password": "a", "password_confirm": "b"})
        with app.app_context():
            assert User.query.count() == 0

        r = c.post("/primeiro-acesso", data={"username": "op", "password": "a", "password_confirm": "a"})
        assert r.status_code == 302 and r.headers["Location"].endswith("/dashboard")
        assert c.get("/dashboard").status_code == 200

        outro = app.test_client()
        assert "Repita a senha" not in outro.get("/login").get_data(as_text=True)
        outro.post("/primeiro-acesso", data={"username": "intruso", "password": "x", "password_confirm": "x"})
        with app.app_context():
            assert [u.username for u in User.query.all()] == ["op"]
    finally:
        with app.app_context():
            User.query.filter_by(username="op").delete()
            ucontrol_main.db.session.commit()


def test_copyrighted_bibles_only_from_private_folder(tmp_path, monkeypatch):
    """Repositório/instalador só traz as Bíblias de licença aberta; NVI, ACF
    etc. entram pela pasta privada (fora do git). Sem a ACF, o padrão é a
    Bíblia Livre; nome de tradução vindo da URL não sai da pasta."""
    import paths
    from blueprints import bible

    monkeypatch.setattr(paths, "BIBLES_PRIVATE_DIR", str(tmp_path))
    monkeypatch.setattr(bible, "_bible_metadata", None)
    monkeypatch.setattr(bible, "_bible_cache", {})
    meta = bible.load_bible_metadata()
    assert "blivre" in meta["translations"] and "nvi" not in meta["translations"]
    assert not any(n.startswith("nvi") for n in os.listdir(paths.BIBLES_DIR))
    assert bible.default_translation() == "blivre"
    assert bible._bible_path("../instance/bibles/x") is None

    (tmp_path / "nvi.json").write_text('[{"abbrev": "gn", "chapters": [["No princípio"]]}]', encoding="utf-8")
    monkeypatch.setattr(bible, "_bible_metadata", None)
    assert "nvi" in bible.load_bible_metadata()["translations"]
    assert bible.load_bible("nvi")[0]["chapters"][0][0] == "No princípio"
    monkeypatch.setattr(bible, "_bible_metadata", None)


def test_help_has_every_menu_section_and_no_default_password(client):
    """Ajuda abre sem login (e tem QR code): já ensinou uma senha padrão
    admin/1234 e tinha contato falso. Todo tópico do menu tem conteúdo."""
    import re

    html = client.get("/help").get_data(as_text=True)
    js = open(os.path.join(ucontrol_main.app.static_folder, "js", "pages", "help.js"), encoding="utf-8").read()
    secoes = re.findall(r'data-section="(\w+)"', html)
    assert secoes and all(re.search(rf"^    {s}: `", js, re.M) for s in secoes)
    assert "1234" not in js and "exemplo.com" not in js and "imges_help" not in js


def test_cannot_remove_self_or_last_user(app, logged_in_client):
    """Sem nenhum usuário, /login volta a oferecer "criar o primeiro" pra
    quem chegar antes — então ninguém remove a si mesmo nem o último."""
    from werkzeug.security import generate_password_hash

    with app.app_context():
        eu = User.query.filter_by(username="tester").first()
        outro = User(username="outro", password=generate_password_hash("x", method="pbkdf2:sha256"))
        ucontrol_main.db.session.add(outro)
        ucontrol_main.db.session.commit()
        eu_id, outro_id = eu.id, outro.id

    logged_in_client.post(f"/remover_usuario/{eu_id}")
    with app.app_context():
        assert ucontrol_main.db.session.get(User, eu_id) is not None

    logged_in_client.post(f"/remover_usuario/{outro_id}")
    with app.app_context():
        assert ucontrol_main.db.session.get(User, outro_id) is None
        assert User.query.count() >= 1


def test_update_check_compares_versions_and_reads_release(monkeypatch):
    import updates

    assert updates.parse_version("v1.10.0") > updates.parse_version("1.9.9")
    assert updates.parse_version("lixo") < updates.parse_version("0.0.1")

    class Resp:
        status_code = 200

        def raise_for_status(self):
            pass

        def json(self):
            return {"tag_name": "v9.9.9", "body": "Novidades", "html_url": "https://github.com/x",
                    "assets": [{"name": "U-Control-Setup-9.9.9.exe", "size": 3, "digest": "sha256:ab",
                                "browser_download_url": updates.DOWNLOAD_PREFIX + "v9.9.9/U-Control-Setup-9.9.9.exe"}]}

    monkeypatch.setattr(updates.requests, "get", lambda *a, **kw: Resp())
    rel = updates._fetch_latest()
    assert rel["version"] == "9.9.9" and rel["installer"]["digest"] == "sha256:ab"

    Resp.status_code = 404  # repositório ainda sem Release: consultou, não há versão
    assert updates._fetch_latest() is None


def test_update_status_and_install_only_from_the_server_pc(logged_in_client, client, monkeypatch):
    """Selo/página de versão nova; "Baixar e instalar" (fecha o programa)
    só no Windows e só pra quem está no próprio PC — nunca pelo celular
    nem pelo túnel (que também chega de 127.0.0.1)."""
    import updates

    rel = {"version": "9.9.9", "notes": "Novidades", "url": "https://github.com/x",
           "installer": {"name": "s.exe", "url": "https://exemplo.com/s.exe", "size": 1, "digest": None}}
    monkeypatch.setitem(updates._cache, "release", rel)
    monkeypatch.setitem(updates._cache, "quando", 10**12)  # não busca no GitHub

    assert client.get("/api/update-status").status_code == 302  # exige login
    s = logged_in_client.get("/api/update-status").get_json()
    assert s["available"] and s["current"] == updates.current_version() and s["kind"] == "servidor"
    assert not s["can_install"]
    assert 'id="site-nav-update"' in logged_in_client.get("/dashboard").get_data(as_text=True)
    assert logged_in_client.get("/atualizacao").status_code == 200

    monkeypatch.setattr(updates, "install_kind", lambda: "windows")
    assert logged_in_client.get("/api/update-status").get_json()["can_install"]
    celular = {"REMOTE_ADDR": "192.168.0.20"}
    assert not logged_in_client.get("/api/update-status", environ_base=celular).get_json()["can_install"]
    assert logged_in_client.post("/api/update/install", environ_base=celular).status_code == 403
    assert logged_in_client.post("/api/update/install", headers={"CF-Connecting-IP": "1.2.3.4"}).status_code == 403
    # instalador fora das Releases do repositório: recusa, não baixa
    r = logged_in_client.post("/api/update/install")
    assert r.status_code == 400 and updates._instalacao["estado"] is None

    monkeypatch.setitem(rel, "version", "0.0.1")
    assert not logged_in_client.get("/api/update-status").get_json()["available"]


def test_install_libreoffice_button_on_windows(logged_in_client, monkeypatch):
    """Windows sem LibreOffice: a atualização pelo programa nunca baixa
    (/MERGETASKS=!libreoffice), então quem instalou a 1.0.0 ou desmarcou a
    opção ficava sem converter PowerPoint. O botão roda o mesmo instalador
    com a opção ligada — mesmo sem versão nova — e só do próprio PC."""
    import updates
    from blueprints import gallery

    rel = {"version": updates.current_version(), "notes": "", "url": "https://github.com/x",
           "installer": {"name": "s.exe", "url": updates.DOWNLOAD_PREFIX + "v1/s.exe", "size": 1, "digest": None}}
    monkeypatch.setitem(updates._cache, "release", rel)
    monkeypatch.setitem(updates._cache, "quando", 10**12)
    monkeypatch.setattr(updates, "install_kind", lambda: "windows")
    monkeypatch.setattr(gallery, "_find_libreoffice", lambda: None)
    chamadas = []
    monkeypatch.setattr(updates, "_baixar_e_instalar", lambda inst, libreoffice=False: chamadas.append(libreoffice))
    monkeypatch.setattr(updates.threading, "Thread",
                        lambda target, args, daemon: type("T", (), {"start": lambda self: target(*args)})())
    monkeypatch.setitem(updates._instalacao, "estado", None)

    s = logged_in_client.get("/api/update-status").get_json()
    assert s["libreoffice"] is False and s["can_install_libreoffice"] and not s["available"]
    celular = {"REMOTE_ADDR": "192.168.0.20"}
    assert not logged_in_client.get("/api/update-status", environ_base=celular).get_json()["can_install_libreoffice"]
    assert logged_in_client.post("/api/update/install-libreoffice", environ_base=celular).status_code == 403
    assert chamadas == []

    assert logged_in_client.post("/api/update/install-libreoffice").get_json() == {"ok": True}
    assert chamadas == [True] and updates._instalacao["libreoffice"] is True
    monkeypatch.setitem(updates._instalacao, "estado", None)
    # sem versão nova, o Baixar e instalar comum continua recusando
    assert logged_in_client.post("/api/update/install").status_code == 400

    monkeypatch.setattr(gallery, "_find_libreoffice", lambda: "C:/LibreOffice/program/soffice.exe")
    assert not logged_in_client.get("/api/update-status").get_json()["can_install_libreoffice"]
    assert logged_in_client.post("/api/update/install-libreoffice").status_code == 400


def test_pptx_without_libreoffice_on_windows_says_how_to_install(logged_in_client, monkeypatch, tmp_path):
    import io
    import updates
    from blueprints import gallery
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(gallery, "IMAGE_FOLDER", str(tmp_path))
    monkeypatch.setattr(gallery, "_find_libreoffice", lambda: None)
    monkeypatch.setattr(updates, "install_kind", lambda: "windows")
    r = logged_in_client.post("/upload", data={"images": (io.BytesIO(b"x"), "culto.pptx")},
                              content_type="multipart/form-data")
    assert "Instalar LibreOffice" in r.get_data(as_text=True)


def test_libreoffice_found_in_windows_program_files(monkeypatch, tmp_path):
    """O instalador do LibreOffice no Windows não põe no PATH: antes o
    U-Control nunca achava, mesmo instalado."""
    from blueprints import gallery

    soffice = tmp_path / "LibreOffice" / "program" / "soffice.exe"
    soffice.parent.mkdir(parents=True)
    soffice.write_text("")
    monkeypatch.setattr(gallery.shutil, "which", lambda name: None)
    monkeypatch.setenv("ProgramFiles", str(tmp_path))
    real_exists = os.path.exists
    monkeypatch.setattr(gallery.os.path, "exists", lambda p: p == str(soffice) or (real_exists(p) and not p.startswith("/usr") and not p.startswith("/Applications")))
    assert gallery._find_libreoffice() == str(soffice)


def test_ticker_each_screen_keeps_its_own_aviso(app):
    """Mandar pra uma tela não mexe nas outras: aviso A no público, B no
    palco, nada na transmissão; tirar do palco deixa o do público."""
    op = _operator_socket(app)
    try:
        op.emit("stop_ticker", {"target": "all"})
        op.emit("set_ticker", {"text": "A", "targets": ["public"]})
        op.emit("set_ticker", {"text": "B", "targets": ["monitor"]})
        api = app.test_client().get("/api/ticker").get_json()
        assert api["by_target"] == {"public": "A", "monitor": "B"}

        op.emit("stop_ticker", {"targets": ["monitor"]})
        assert app.test_client().get("/api/ticker").get_json()["by_target"] == {"public": "A"}

        op.emit("set_ticker", {"text": "C", "targets": ["public", "obs"]})
        assert app.test_client().get("/api/ticker").get_json()["by_target"] == {"public": "C", "obs": "C"}

        op.emit("set_ticker", {"text": "Todos", "target": "all"})  # formato antigo
        assert set(app.test_client().get("/api/ticker").get_json()["by_target"]) == {"public", "monitor", "obs"}
    finally:
        op.emit("stop_ticker", {"target": "all"})
        op.disconnect()


# --- PowerPoint animado (blueprints/apresentacao.py) ---------------------

def _pptx_simples(tmp_path, nome, oculto=None, transicao=False):
    import io
    pptx = pytest.importorskip("pptx")
    from lxml import etree
    pres = pptx.Presentation()
    for i in range(3):
        slide = pres.slides.add_slide(pres.slide_layouts[5])
        slide.shapes.title.text = f"Slide {i + 1}"
        if i == oculto:
            slide._element.set("show", "0")
        if transicao and i == 1:
            slide._element.append(etree.fromstring(
                '<p:transition xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"><p:fade/></p:transition>'))
    path = tmp_path / nome
    buf = io.BytesIO()
    pres.save(buf)
    path.write_bytes(buf.getvalue())
    return path


def test_pptx_animado_detecta_transicao_e_tira_ocultos(tmp_path):
    import zipfile
    from blueprints import gallery

    assert not gallery._pptx_animado(str(_pptx_simples(tmp_path, "parado.pptx")))
    animado = _pptx_simples(tmp_path, "animado.pptx", oculto=0, transicao=True)
    assert gallery._pptx_animado(str(animado))

    # SVG do LibreOffice inclui slide oculto e o PDF não: a cópia sem os
    # ocultos mantém o slide N do SVG = imagem N da galeria
    copia = gallery._pptx_sem_ocultos(str(animado), str(tmp_path))
    with zipfile.ZipFile(copia) as zf:
        assert zf.read("ppt/presentation.xml").decode().count("<p:sldId ") == 2
    sem_oculto = _pptx_simples(tmp_path, "todos.pptx", transicao=True)
    assert gallery._pptx_sem_ocultos(str(sem_oculto), str(tmp_path)) == str(sem_oculto)


def test_lista_fotos_marca_slides_animados_e_exclusao_leva_o_svg(logged_in_client, tmp_path, monkeypatch):
    pasta = tmp_path / "static" / "imagens" / "Culto"
    pasta.mkdir(parents=True)
    monkeypatch.chdir(tmp_path)
    for nome in ("Avisos_slide-0001.jpg", "Avisos_slide-0002.jpg", "foto.jpg", "Outro_slide-0001.jpg"):
        (pasta / nome).write_bytes(b"jpg")
    (pasta / "Avisos_slide.svg").write_text("<svg/>")

    fotos = {f["url"].rsplit("/", 1)[1]: f for f in logged_in_client.get("/lista-fotos?folder=Culto").get_json()["fotos"]}
    assert fotos["Avisos_slide-0002.jpg"]["animado"] == {"svg": "/static/imagens/Culto/Avisos_slide.svg", "slide": 1}
    assert "animado" not in fotos["foto.jpg"]
    assert "animado" not in fotos["Outro_slide-0001.jpg"]  # sem SVG ao lado
    assert "Avisos_slide.svg" not in fotos  # o SVG não aparece como foto

    logged_in_client.post("/delete_images", json={"folder": "Culto", "image_names": ["Avisos_slide-0001.jpg"]})
    assert (pasta / "Avisos_slide.svg").exists()  # ainda tem um slide
    logged_in_client.post("/delete_images", json={"folder": "Culto", "image_names": ["Avisos_slide-0002.jpg"]})
    assert not (pasta / "Avisos_slide.svg").exists()


def test_apresentacao_sincroniza_telas(app, client):
    from urllib.parse import quote
    import telao
    from blueprints import apresentacao

    svg = "/static/imagens/Culto/Avisos_slide.svg"
    url = lambda n: f"/apresentacao?svg={quote(svg)}&slide={n}"
    assert client.get(url(0)).status_code == 200  # tela: sem login

    tela = ucontrol_main.socketio.test_client(app)  # sem login
    operador = _operator_socket(app)
    try:
        operador.emit("show_image", {"image_url": url(1)})
        assert client.get("/api/apresentacao").get_json()["slide"] == 1
        assert telao.describe({"kind": "page", "url": url(1)})["label"] == "Apresentação · Avisos"
        tela.get_received()

        # a tela conta onde parou (sem login); o servidor guarda e repassa
        tela.emit("apresentacao_pos", {"svg": svg, "slide": 1, "step": 1, "slides": 3, "steps": 2})
        e = client.get("/api/apresentacao").get_json()
        assert (e["slide"], e["step"], e["slides"]) == (1, 1, 3)
        tela.emit("apresentacao_pos", {"svg": "/static/imagens/x_slide.svg", "slide": 9, "step": 0, "slides": 9, "steps": 0})
        assert client.get("/api/apresentacao").get_json()["slide"] == 1  # outra apresentação: ignora

        # Avançar vai com a posição de partida e as telas que obedecem
        # (aqui as duas: "Os dois", sem dono; ver tests/test_destinos.py)
        tela.get_received()
        operador.emit("apresentacao_cmd", {"cmd": "next"})
        cmds = [m["args"][0] for m in tela.get_received() if m["name"] == "apresentacao_cmd"]
        assert cmds == [{"cmd": "next", "svg": svg, "slide": 1, "step": 1, "telas": ["monitor", "public"]}]

        # tela sem login não comanda
        tela.emit("apresentacao_cmd", {"cmd": "next"})
        assert not [m for m in tela.get_received() if m["name"] == "apresentacao_cmd"]

        # outro slide da mesma apresentação: pula sem recarregar as telas
        operador.emit("show_image", {"image_url": url(2)})
        recebidos = tela.get_received()
        assert not [m for m in recebidos if m["name"] == "display_image"]
        assert [m["args"][0] for m in recebidos if m["name"] == "apresentacao_cmd"] == [
            {"cmd": "goto", "svg": svg, "slide": 2, "step": 0, "telas": ["monitor", "public"]}]
    finally:
        tela.disconnect()
        operador.disconnect()
        apresentacao._estado.update(svg=None, slide=0, step=0, slides=None, steps=None)


def test_apresentacao_parse_url_recusa_caminho_de_fora():
    from blueprints.apresentacao import parse_url
    assert parse_url("/apresentacao?svg=/static/imagens/a_slide.svg&slide=3") == ("/static/imagens/a_slide.svg", 3)
    assert parse_url("/apresentacao?svg=/etc/passwd&slide=1")[0] is None
    assert parse_url("/apresentacao?svg=/static/imagens/a.jpg")[0] is None
    assert parse_url("/clock") == (None, 0)


# --- Backup (blueprints/backup.py) ----------------------------------------

def test_backup_exige_login(client):
    for url in ("/backup", "/api/backup/baixar", "/api/backup/resumo"):
        assert client.get(url).status_code in (302, 401)
    assert client.post("/api/backup/restaurar").status_code in (302, 401)


def test_backup_baixar_traz_manifest_banco_e_fotos(logged_in_client, tmp_path, monkeypatch):
    import io
    import json
    import zipfile
    import paths

    (tmp_path / "static" / "imagens" / "Culto").mkdir(parents=True)
    (tmp_path / "static" / "imagens" / "Culto" / "foto.jpg").write_bytes(b"jpg")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(paths, "AUDIO_DIR", str(tmp_path / "audio"))
    monkeypatch.setattr(paths, "BIBLES_PRIVATE_DIR", str(tmp_path / "bibles"))

    resp = logged_in_client.get("/api/backup/baixar")
    assert resp.status_code == 200
    zf = zipfile.ZipFile(io.BytesIO(resp.data))
    assert {"manifest.json", "banco/users.db", "imagens/Culto/foto.jpg"} <= set(zf.namelist())
    assert json.loads(zf.read("manifest.json"))["app"] == "U-Control"


def test_backup_restaurar_recusa_arquivo_estranho(logged_in_client):
    import io
    import json
    import zipfile

    def enviar(dados):
        return logged_in_client.post("/api/backup/restaurar", data={"arquivo": (io.BytesIO(dados), "b.zip")},
                                     content_type="multipart/form-data")

    assert "não é um backup" in enviar(b"qualquer coisa").get_json()["error"]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("manifest.json", json.dumps({"app": "U-Control", "formato": 1}))
        zf.writestr("banco/users.db", b"")
        zf.writestr("imagens/../../fora.txt", "x")
    resp = enviar(buf.getvalue())
    assert resp.status_code == 400 and "estranho" in resp.get_json()["error"]
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("manifest.json", json.dumps({"app": "U-Control", "formato": 99}))
        zf.writestr("banco/users.db", b"")
    assert "mais nova" in enviar(buf.getvalue()).get_json()["error"]


# --- Exportar e importar (blueprints/pacote.py) ---------------------------

def test_pacote_mesma_musica_ignora_maiuscula_acento_e_espaco():
    from blueprints.pacote import _chave
    assert _chave("Grande é o Senhor", "Adhemar ") == _chave("grande e o  senhor", "ADHEMAR")
    assert _chave("Santo", "A") != _chave("Santo", "B")


def test_pacote_reescreve_links_do_culto_pros_ids_daqui():
    from blueprints.pacote import _reescrever_ordem
    ordem = {"tipo": "Culto", "itens": [
        {"title": "a", "url": "/lyrics/3"}, {"title": "b", "url": "/lyrics/30?x=1"},
        {"title": "c", "url": "/order/2026-10-25"}, {"anyText": "Avisos"}]}
    nova = _reescrever_ordem(ordem, {3: 101, 30: 7})
    assert [i.get("url") for i in nova["itens"]] == ["/lyrics/101", "/lyrics/7?x=1", "/order/2026-10-25", None]
    assert ordem["itens"][0]["url"] == "/lyrics/3"  # não mexe no original


def test_pacote_recusa_backup_e_caminho_malicioso(tmp_path):
    import json
    import zipfile
    from blueprints.pacote import PacoteInvalido, ler_pacote

    def zipar(nome, manifest, extra=()):
        caminho = tmp_path / nome
        with zipfile.ZipFile(caminho, "w") as zf:
            zf.writestr("manifest.json", json.dumps(manifest))
            zf.writestr("pacote.json", json.dumps({"musicas": [], "cultos": {}, "pastas": ["Fotos"]}))
            for n in extra:
                zf.writestr(n, "x")
        return str(caminho)

    with pytest.raises(PacoteInvalido, match="backup completo"):
        ler_pacote(zipar("b.zip", {"app": "U-Control", "formato": 1}))
    with pytest.raises(PacoteInvalido, match="estranho"):
        ler_pacote(zipar("m.zip", {"app": "U-Control", "tipo": "pacote", "formato": 1}, ["imagens/Fotos/../../x.jpg"]))
    with pytest.raises(PacoteInvalido, match="estranho"):
        ler_pacote(zipar("o.zip", {"app": "U-Control", "tipo": "pacote", "formato": 1}, ["imagens/Outra/x.jpg"]))
    _, dados, arquivos = ler_pacote(zipar("ok.zip", {"app": "U-Control", "tipo": "pacote", "formato": 1}, ["imagens/Fotos/a.jpg"]))
    assert arquivos == {"Fotos": [("a.jpg", 1)]}


def test_pacote_paginas_exigem_login(client):
    for url in ("/pacote", "/api/pacote/itens"):
        assert client.get(url).status_code in (302, 401)
    for url in ("/api/pacote/exportar", "/api/pacote/analisar", "/api/pacote/importar"):
        assert client.post(url).status_code in (302, 401)


# --- Desligar o U-Control (blueprints/desligar.py, só Windows) -----------

def test_desligar_so_aparece_no_windows_e_no_proprio_pc(logged_in_client, monkeypatch):
    import desktop_ponte

    # Pi/Docker: ninguém registrou -> sem botão e sem rota
    monkeypatch.setattr(desktop_ponte, "_desligar", None)
    assert "Desligar o U-Control" not in logged_in_client.get("/control").get_data(as_text=True)
    assert logged_in_client.get("/desligar").status_code == 404
    assert logged_in_client.post("/api/desligar").status_code == 403

    chamado = []
    monkeypatch.setattr(desktop_ponte, "_desligar", lambda: chamado.append(1))
    monkeypatch.setattr(desktop_ponte.threading, "Timer", lambda _s, f: type("T", (), {"start": staticmethod(f)}))
    # pelo túnel / celular: não
    tunel = {"X-Forwarded-For": "200.1.2.3"}
    assert "Desligar o U-Control" not in logged_in_client.get("/control", headers=tunel).get_data(as_text=True)
    assert logged_in_client.post("/api/desligar", headers=tunel).status_code == 403
    assert logged_in_client.post("/api/desligar", environ_base={"REMOTE_ADDR": "192.168.0.20"}).status_code == 403
    assert not chamado
    # no próprio computador: sim
    assert "Desligar o U-Control" in logged_in_client.get("/control").get_data(as_text=True)
    assert logged_in_client.get("/desligar").status_code == 200
    assert logged_in_client.post("/api/desligar").get_json() == {"ok": True}
    assert chamado == [1]


def test_desligar_exige_login(client, monkeypatch):
    import desktop_ponte
    monkeypatch.setattr(desktop_ponte, "_desligar", lambda: None)
    assert client.post("/api/desligar").status_code in (302, 401)


# --- Fontes e imagens do PowerPoint (pptx_fontes.py, pptx_imagens.py) ----

def test_fonte_embutida_sai_do_eot():
    import struct
    import pptx_fontes

    ttf = b"\x00\x01\x00\x00" + b"fonte de verdade"
    def eot(flags, dados):
        cabecalho = bytearray(82)
        struct.pack_into("<IIII", cabecalho, 0, len(cabecalho) + len(dados), len(dados), 0x20002, flags)
        struct.pack_into("<H", cabecalho, 34, 0x504C)
        return bytes(cabecalho) + dados

    assert pptx_fontes._ttf_do_eot(eot(0, ttf)) == ttf
    assert pptx_fontes._ttf_do_eot(eot(0x10000000, bytes(b ^ 0x50 for b in ttf))) == ttf  # XOR
    assert pptx_fontes._ttf_do_eot(eot(0x4, ttf)) is None  # comprimida (MTX): não dá
    assert pptx_fontes._ttf_do_eot(ttf) == ttf  # TTF puro
    assert pptx_fontes._ttf_do_eot(b"qualquer coisa") is None


def test_gif_girado_volta_a_girar_no_svg():
    import pptx_imagens

    # GIF do Canva girado -111,9°: o LibreOffice grava a caixa do giro
    # (x=-27189 y=-11318 46238x59704) com o GIF reto e esticado dentro
    pic = ('<p:pic><a:blip r:embed="rId2"/><a:xfrm flipH="false" flipV="false" rot="-6714334">'
           '<a:off x="-10978702" y="1527947"/><a:ext cx="19028773" cy="10288223"/></a:xfrm></p:pic>')

    class Zip:
        def read(self, _):
            return pic.encode()

    girados = pptx_imagens._gifs_girados(Zip(), "s", {"rId2": "ppt/media/a.gif"}, {"ppt/media/a.gif"})
    attrs = pptx_imagens._girar(' x="-27189" y="-11318" width="46238" height="59704" ', girados)
    assert 'transform="rotate(-111.906' in attrs
    assert 'width="52858" height="28578"' in attrs  # tamanho reto do PowerPoint
    sem = ' x="0" y="0" width="100" height="100" '
    assert pptx_imagens._girar(sem, girados) == sem  # outra imagem: não mexe


def test_conversoes_mostram_a_etapa_por_pasta(client):
    import conversoes
    conversoes.comecar("Culto", "Avisos", animada=True)
    conversoes.comecar("Outra", "Fotos", animada=False)
    assert [c["etapa"] for c in client.get("/api/conversoes?folder=Culto").get_json()] == ["slides"]
    conversoes.etapa("Culto", "Avisos", "animada", slides=10)
    c = client.get("/api/conversoes?folder=Culto").get_json()[0]
    assert (c["nome"], c["etapa"], c["slides"]) == ("Avisos", "animada", 10)
    conversoes.etapa("Culto", "Avisos", "pronto", animada=True)
    conversoes.etapa(None, "Avisos", "erro")  # conversão sem registro: ignora
    assert client.get("/api/conversoes?folder=Culto").get_json()[0]["etapa"] == "pronto"
    conversoes._estado.clear()


# --- Importar músicas (importar_musicas.py, blueprints/importar.py) ------

def test_importar_le_os_formatos_e_poe_acorde_em_cima_da_letra():
    import io
    import json
    import zipfile
    import importar_musicas as im

    assert im._linha_com_acordes("[G]Santo, [D/F#]santo") == "G      D/F#\nSanto, santo"
    assert im._linha_com_acordes("sem acorde") == "sem acorde"

    cho = im.ler("x.cho", b"{title: Santo}\n{artist: Fulano}\n[G]Quem [D]vem\n\n{soc}\n[C]Coro\n{eoc}\n")[0]
    assert (cho["title"], cho["author"]) == ("Santo", "Fulano")
    assert [s["title"] for s in cho["sections"]] == ["Verso 1", "Refrão"]
    assert cho["sections"][0]["text"] == ["G    D\nQuem vem"]

    ol = ('<song xmlns="http://openlyrics.info/namespace/2009/song"><properties><titles><title>Graça</title></titles>'
          '<authors><author>Newton</author></authors></properties><lyrics><verse name="v1"><lines>'
          '<chord name="D"/>Graça <chord name="G"/>sublime<br/>linha dois</lines></verse><verse name="c">'
          '<lines>Coro</lines></verse></lyrics></song>').encode()
    m = im.ler("g.xml", ol)[0]
    assert [s["title"] for s in m["sections"]] == ["Verso 1", "Refrão"]
    assert m["sections"][0]["text"] == ["D     G\nGraça sublime\nlinha dois"]

    holy = json.dumps([{"title": "Hino", "artist": "Harpa", "slides": [{"text": "a\nb", "slide_description": "Coro"}]},
                       {"title": "Antigo", "lyrics": {"paragraphs": [{"text": "x"}]}}]).encode()
    h = im.ler("h.json", holy)
    assert [(x["title"], x["sections"][0]["title"]) for x in h] == [("Hino", "Coro"), ("Antigo", "Verso 1")]

    t = im.ler("Hino da Casa.txt", "Primeiro\n\n[Refrão]\nGlória\n".encode("cp1252"))[0]
    assert t["title"] == "Hino da Casa" and [s["title"] for s in t["sections"]] == ["Verso 1", "Refrão"]

    z = io.BytesIO()
    with zipfile.ZipFile(z, "w") as zf:
        zf.writestr("a.cho", "{title: A}\nla")
        zf.writestr("b.txt", "lb")
        zf.writestr("c.muf", "?")
    assert sorted(m["title"] for m in im.ler("lote.zip", z.getvalue())) == ["A", "b"]
    with pytest.raises(im.ArquivoInvalido, match="muf"):
        im.ler("x.muf", b"?")
    with pytest.raises(im.ArquivoInvalido):
        im.ler("x.json", b"{nao e json")


def test_importar_confere_e_soma_sem_estragar_as_daqui(logged_in_client):
    import io
    from songs_store import get_song, musicas_por_chave, chave_musica, save_song, next_song_id

    with logged_in_client.application.app_context():
        nid = next_song_id()
        save_song({"id": nid, "title": "Importada Daqui", "author": "Igreja",
                   "sections": [{"title": "V", "text": ["versão daqui"]}], "video_url": "https://youtu.be/x"})

    def enviar(*arquivos):
        return logged_in_client.post("/api/importar-musicas/analisar", content_type="multipart/form-data",
                                     data={"arquivos": [(io.BytesIO(d), n) for n, d in arquivos]}).get_json()

    a = enviar(("a.cho", b"{title: importada daqui}\n{artist: IGREJA}\nversao de casa"),
               ("b.cho", b"{title: Importada Nova}\nnova"), ("c.muf", b"?"))
    st = {m["title"]: m["status"] for m in a["musicas"]}
    assert st == {"importada daqui": "diferente", "Importada Nova": "nova"} and len(a["erros"]) == 1
    i_dif = next(m["i"] for m in a["musicas"] if m["status"] == "diferente")
    todas = [m["i"] for m in a["musicas"]]

    # sem marcar "substituir": a daqui fica
    r = logged_in_client.post("/api/importar-musicas/importar", json={"token": a["token"], "importar": todas}).get_json()
    assert (r["novas"], r["puladas"], r["substituidas"]) == (1, 1, 0)
    with logged_in_client.application.app_context():
        assert get_song(nid)["sections"][0]["text"] == ["versão daqui"]

    # substituindo: troca a letra, mantém id e o que só existe aqui (vídeo)
    a = enviar(("a.cho", b"{title: importada daqui}\n{artist: IGREJA}\nversao de casa"))
    r = logged_in_client.post("/api/importar-musicas/importar",
                              json={"token": a["token"], "importar": [0], "substituir": [0]}).get_json()
    assert r["substituidas"] == 1
    with logged_in_client.application.app_context():
        musica = get_song(nid)
        assert musica["sections"][0]["text"] == ["versao de casa"] and musica["video_url"] == "https://youtu.be/x"
        assert chave_musica("Importada Nova", "") in musicas_por_chave()
    assert logged_in_client.post("/api/importar-musicas/importar", json={"token": a["token"]}).status_code == 400


# --- Bíblia em duas versões (blueprints/bible.py: com_segunda_versao) ----

def test_biblia_segunda_versao_vai_junto_pro_telao(app, logged_in_client):
    from blueprints import bible

    payload = {"reference": "João 3:16", "book": "João", "chapter": 3,
               "verses": [{"num": 16, "text": "Porque Deus amou"}], "version": "Bíblia Livre"}
    with app.app_context():
        bible.set_second_translation("")
        assert bible.com_segunda_versao(payload) is payload  # desligado: igual

    assert logged_in_client.post("/api/bible/set_translation2", json={"translation": "xyz"}).status_code == 400
    assert logged_in_client.post("/api/bible/set_translation2", json={"translation": "nbv"}).get_json()["success"]
    assert 'value="nbv" selected' in logged_in_client.get("/bible/jo/3?translation=blivre").get_data(as_text=True)

    operador = _operator_socket(app)
    tela = ucontrol_main.socketio.test_client(app)
    try:
        tela.get_received()
        operador.emit("update_bible", payload)
        recebido = next(m["args"][0] for m in tela.get_received() if m["name"] == "update_bible")
        assert recebido["version2_abbrev"] == "NBV" and recebido["version_abbrev"] == "BLIVRE"
        assert recebido["verses2"][0]["num"] == 16 and "Deus" in recebido["verses2"][0]["text"]
        # tela que abre depois recebe as duas
        assert logged_in_client.get("/api/bible/current").get_json()["version2"] == "Nova Bíblia Viva"
        with app.app_context():
            # a mesma versão nas duas, ou versículo que não existe: só uma
            assert "verses2" not in bible.com_segunda_versao({**payload, "version": "Nova Bíblia Viva"})
            assert "verses2" not in bible.com_segunda_versao({**payload, "verses": [{"num": 999, "text": "x"}]})
    finally:
        operador.disconnect()
        tela.disconnect()
        logged_in_client.post("/api/bible/set_translation2", json={"translation": ""})


# --- Atalhos / Stream Deck (blueprints/atalhos.py) -----------------------

def test_atalhos_exigem_chave_e_comandam_o_telao(app, client, logged_in_client):
    import display_state
    from blueprints import atalhos

    with app.test_request_context():
        chave = atalhos.chave()
    assert chave in logged_in_client.get("/atalhos").get_data(as_text=True)
    assert client.get("/api/atalho/tela-preta").status_code == 401
    assert client.get("/api/atalho/tela-preta?chave=errada").status_code == 401
    assert client.get(f"/api/atalho/nao-existe?chave={chave}").status_code == 404

    tela = ucontrol_main.socketio.test_client(app)
    try:
        tela.get_received()
        r = client.post("/api/atalho/tela-preta-ligar", headers={"X-UControl-Chave": chave})
        assert r.get_json() == {"ok": True, "tela_preta": True, "tipo": "preta"} and display_state._blackout_active is True
        assert any(m["name"] == "blackout" and m["args"][0]["active"] for m in tela.get_received())
        assert client.get(f"/api/atalho/tela-preta?chave={chave}").get_json()["tela_preta"] is False

        r = client.get(f"/api/atalho/aviso?chave={chave}&texto=Culto%2019h&telas=public")
        assert r.get_json()["ok"] and client.get("/api/ticker").get_json()["by_target"]["public"] == "Culto 19h"
        assert client.get(f"/api/atalho/aviso?chave={chave}").status_code == 409  # sem texto
        client.get(f"/api/atalho/aviso-tirar?chave={chave}")

        # liberar: o que está preparado vai ao ar
        operador = _operator_socket(app)
        operador.emit("stage_content", {"kind": "image", "payload": {"image_url": "/clock"}, "label": "Relógio"})
        r = client.get(f"/api/atalho/liberar?chave={chave}").get_json()
        assert r == {"ok": True, "liberado": "Relógio"}
        assert client.get(f"/api/atalho/liberar?chave={chave}").get_json()["ok"] is False
        # Letra: liberar apaga o preparado — o rótulo tem que ser lido antes
        # (lendo depois dava DetachedInstanceError e o atalho respondia erro)
        operador.emit("stage_content", {"kind": "lyrics", "label": "Música — Verso 1", "payload":
                                        {"songId": 1, "sectionIndex": 0, "title": "Verso 1", "text": "x", "type": "text"}})
        r = client.get(f"/api/atalho/liberar?chave={chave}")
        assert r.status_code == 200 and r.get_json() == {"ok": True, "liberado": "Música — Verso 1"}
        operador.emit("stop_live_follow", {})
        operador.disconnect()

        # sem Controle aberto, "próximo" explica
        r = client.get(f"/api/atalho/proximo?chave={chave}")
        assert r.status_code == 409 and "Controle" in r.get_json()["erro"]
    finally:
        tela.disconnect()
        display_state._blackout_active = False
        display_state._telas_neutras.update(public=None, monitor=None)

    with app.test_request_context():
        nova = atalhos.trocar_chave()
    assert nova != chave and client.get(f"/api/atalho/relogio?chave={chave}").status_code == 401


# --- Site no telão (navegador_telao.py, blueprints/site.py) --------------

def test_site_no_telao_so_aparece_com_area_de_trabalho(logged_in_client, monkeypatch):
    import desktop_ponte
    import navegador_telao

    monkeypatch.setattr(desktop_ponte, "_janelas", {})  # Pi/Docker: sem navegador registrado
    html = logged_in_client.get("/control").get_data(as_text=True)
    assert 'data-open-tool="site"' not in html
    r = logged_in_client.post("/api/site/abrir", json={"url": "igreja.com.br"})
    assert r.status_code == 409 and "Windows" in r.get_json()["erro"]

    monkeypatch.setattr(desktop_ponte, "_janelas", {"navegador": lambda: "/bin/chrome", "monitor_telao": lambda: None,
                                                   "perfil_site": "/tmp/x"})
    assert 'data-open-tool="site"' in logged_in_client.get("/control").get_data(as_text=True)
    assert navegador_telao.normalizar("igreja.com.br/agenda") == "https://igreja.com.br/agenda"
    for ruim in ("", "ftp://x", "javascript:alert(1)"):
        with pytest.raises(navegador_telao.SiteErro):
            navegador_telao.normalizar(ruim)


def test_site_no_telao_rotas_e_sites_salvos(logged_in_client, monkeypatch, tmp_path):
    import navegador_telao

    chamadas = []
    monkeypatch.setattr(navegador_telao, "abrir", lambda url: chamadas.append(("abrir", url)) or {"aberto": True, "url": url})
    monkeypatch.setattr(navegador_telao, "comando", lambda a: chamadas.append(("cmd", a)) or {"aberto": True, "zoom": 1.15})
    monkeypatch.setattr(navegador_telao, "fechar", lambda: chamadas.append(("fechar",)))
    assert logged_in_client.post("/api/site/abrir", json={"url": "x.org"}).get_json()["ok"]
    assert logged_in_client.post("/api/site/comando", json={"acao": "zoom-mais"}).get_json()["zoom"] == 1.15
    logged_in_client.post("/api/site/fechar")
    assert chamadas == [("abrir", "x.org"), ("cmd", "zoom-mais"), ("fechar",)]

    monkeypatch.setattr(logged_in_client.application, "instance_path", str(tmp_path))
    r = logged_in_client.post("/api/site/salvos", json={"url": "igreja.com.br", "nome": "Igreja"}).get_json()
    assert r["salvos"] == [{"nome": "Igreja", "url": "https://igreja.com.br"}]
    logged_in_client.post("/api/site/salvos", json={"url": "https://igreja.com.br", "nome": "De novo"})
    assert [s["nome"] for s in logged_in_client.get("/api/site/salvos").get_json()] == ["De novo"]  # sem repetir
    r = logged_in_client.post("/api/site/salvos/remover", json={"url": "https://igreja.com.br"}).get_json()
    assert r["salvos"] == []
    assert logged_in_client.post("/api/site/salvos", json={"url": "ftp://x"}).status_code == 400


def test_upload_requires_login(client):
    """/upload era aberto (QR code antigo); no Pi exposto na internet
    qualquer um gravava arquivos no disco."""
    response = client.post("/upload", data={}, content_type="multipart/form-data")
    assert response.status_code == 302
    assert "/login" in response.headers["Location"]


def test_socket_only_accepts_same_site_origin():
    import seguranca

    environ = {"HTTP_HOST": "ucontrolibrjoaoxxiii.com"}
    # atrás do Cloudflare o servidor vê http e o navegador manda https
    assert seguranca.mesmo_site("https://ucontrolibrjoaoxxiii.com", environ)
    assert seguranca.mesmo_site("http://192.168.0.10:8585", {"HTTP_HOST": "192.168.0.10:8585"})
    assert seguranca.mesmo_site(None, environ)   # não é navegador
    assert not seguranca.mesmo_site("https://outro-site.com", environ)
    assert not seguranca.mesmo_site("null", environ)


def test_security_headers_and_screens_stay_embeddable(client):
    login = client.get("/login")
    assert login.headers["X-Frame-Options"] == "SAMEORIGIN"
    assert login.headers["X-Content-Type-Options"] == "nosniff"
    # o site da igreja (site-igreja, "ao vivo") mostra o telão num iframe
    tela = client.get("/lyrics/display/public")
    assert "X-Frame-Options" not in tela.headers
    assert tela.headers["X-Content-Type-Options"] == "nosniff"


def test_login_cookie_is_samesite_lax(client):
    cookies = client.get("/login").headers.getlist("Set-Cookie")
    sessao = next(c for c in cookies if c.startswith("session="))
    assert "SameSite=Lax" in sessao


# --- Tradução da interface (i18n.py) ----------------------------------------

def _idioma_salvo(app, valor):
    from models import Setting
    with app.app_context():
        row = Setting.query.first() or Setting()
        row.language = valor
        ucontrol_main.db.session.add(row)
        ucontrol_main.db.session.commit()


def test_language_follows_browser_until_one_is_chosen(app, logged_in_client):
    _idioma_salvo(app, None)
    try:
        pt = logged_in_client.get("/dashboard").get_data(as_text=True)
        assert '<html lang="pt-BR">' in pt and "Ordem do Culto" in pt and "/i18n/" not in pt
        en = logged_in_client.get("/dashboard", headers={"Accept-Language": "en-US,en;q=0.9"}).get_data(as_text=True)
        assert '<html lang="en">' in en and "Order of service" in en and "/i18n/en.js" in en

        # escolhido em Sistema → Idioma vale pra todo mundo, qualquer navegador
        assert logged_in_client.post("/api/idioma", json={"idioma": "en"}).get_json()["ok"]
        assert "Order of service" in logged_in_client.get("/dashboard").get_data(as_text=True)
        assert logged_in_client.post("/api/idioma", json={"idioma": "pt"}).get_json()["ok"]
        assert "Ordem do Culto" in logged_in_client.get(
            "/dashboard", headers={"Accept-Language": "en"}).get_data(as_text=True)
        assert logged_in_client.post("/api/idioma", json={"idioma": "xx"}).status_code == 400
    finally:
        _idioma_salvo(app, None)


def test_language_page_and_js_dictionary(client, logged_in_client):
    assert client.get("/idioma").status_code == 302  # exige login
    html = logged_in_client.get("/idioma", headers={"Accept-Language": "en"}).get_data(as_text=True)
    assert "browser language" in html and 'value="en"' in html
    js = client.get("/i18n/en.js").get_data(as_text=True)  # login e telas também usam
    assert js.startswith("window.UC_I18N = {") and '"Order of service"' in js
    assert client.get("/i18n/pt.js").get_data(as_text=True).strip() == "window.UC_I18N = {};"


def test_every_marked_text_has_an_english_translation():
    """Texto marcado com _() nas páginas, _t() no JS ou rótulo do menu sem
    entrada em translations/en.json apareceria em português no meio da
    tela em inglês — o teste avisa na hora."""
    import glob
    import json
    import re
    import nav_config

    with open("translations/en.json", encoding="utf-8") as f:
        en = json.load(f)
    faltando = set()
    marcados = re.compile(r"""\b_t?\(\s*(['"])((?:(?!\1).)+)\1""")
    # no Python também tr(...) e i18n.gettext(...) (módulos que já usam _ como variável)
    marcados_py = re.compile(r"""\b(?:_|tr|gettext)\(\s*(['"])((?:(?!\1).)+)\1""")
    arquivos = glob.glob("templates/**/*.html", recursive=True) + \
        [p for p in glob.glob("static/js/**/*.js", recursive=True) if "/vendor/" not in p] + \
        glob.glob("*.py") + glob.glob("blueprints/*.py")
    # o próprio mecanismo: os exemplos da documentação não são telas
    arquivos = [p for p in arquivos if os.path.basename(p) not in ("i18n.py", "i18n.js")]
    for caminho in arquivos:
        with open(caminho, encoding="utf-8") as f:
            regex = marcados_py if caminho.endswith(".py") else marcados
            for _aspas, texto in regex.findall(f.read()):
                if texto not in en:
                    faltando.add(f"{caminho}: {texto}")
    for item in nav_config.NAV_ITEMS:
        if "nav" in item["contexts"]:
            for texto in {item["label"], item.get("nav_label") or item["label"]}:
                if texto not in en:
                    faltando.add(f"nav_config.py: {texto}")
    for chave in nav_config.MENU_GROUPS:
        if nav_config.GROUP_LABELS[chave] not in en:
            faltando.add(f"nav_config.py: {nav_config.GROUP_LABELS[chave]}")
    assert not faltando, "Sem tradução em translations/en.json:\n" + "\n".join(sorted(faltando))


def test_church_name_comes_from_settings_not_the_template(app, client, logged_in_client):
    """O calendário dizia "João XXIII" pra qualquer igreja que instalasse."""
    from models import Setting
    html = client.get("/agenda").get_data(as_text=True)
    assert "João XXIII" not in html
    assert logged_in_client.post("/api/agenda/nome-igreja", json={"nome": "Igreja Central"}).get_json()["ok"]
    html = client.get("/agenda").get_data(as_text=True)
    assert "Calendário Igreja Central" in html and "<title>Calendário - Igreja Central" in html
    assert 'value="Igreja Central"' in logged_in_client.get("/agenda/dashboard").get_data(as_text=True)
    logged_in_client.post("/api/agenda/nome-igreja", json={"nome": ""})
    with app.app_context():
        assert Setting.query.first().church_name is None
    assert client.post("/api/agenda/nome-igreja", json={"nome": "x"}).status_code in (302, 401)


def test_help_has_every_topic_in_english(client):
    """A Ajuda em inglês é o texto inteiro de cada tópico (help_en.js):
    tópico novo em help.js sem a versão em inglês ficaria vazio."""
    import re
    pt = open("static/js/pages/help.js", encoding="utf-8").read()
    en = open("static/js/pages/help_en.js", encoding="utf-8").read()
    topicos = lambda src: set(re.findall(r"^    (\w+): `", src, re.M))
    assert topicos(pt) and topicos(pt) == topicos(en)
    html = client.get("/help", headers={"Accept-Language": "en"}).get_data(as_text=True)
    assert "help_en.js" in html and "Troubleshooting" in html
    assert "help_en.js" not in client.get("/help").get_data(as_text=True)


def test_bible_reference_uses_english_book_names_for_english_bibles():
    """Com a KJV, a referência no telão saía "Salmos 46:1". Nas outras
    línguas fica o nome em português (os arquivos delas trazem inglês)."""
    from blueprints.bible import get_book_name
    assert get_book_name("sl", "en_kjv") == "Psalms"
    assert get_book_name("sl", "blivre") == "Salmos"
    assert get_book_name("sl", "ru_synodal") == "Salmos"
    assert get_book_name("sl") == "Salmos"


def test_second_bible_version_found_from_english_book_name(monkeypatch):
    """Com a referência em inglês ("John"), a 2ª versão sumia do telão:
    ela era procurada pelo nome do livro, que só era lido em português."""
    from blueprints import bible
    monkeypatch.setattr(bible, "get_second_translation", lambda: "en_bbe")
    data = {"book": "John", "chapter": 3, "verses": [{"num": 16, "text": "For God so loved"}],
            "version": bible.get_translation_name("en_kjv")}
    out = bible.com_segunda_versao(data)
    assert out.get("version2_abbrev") == "BBE" and out["verses2"][0]["num"] == 16


def test_bible_reference_in_english(app, logged_in_client):
    """A busca só entendia "João 3:16". Agora também "John 3:16", "Ps 23",
    "1 Cor 13:4". "Jn" é Jonas em português e John em inglês: o idioma da
    interface decide (o português continua igual pra quem já usa)."""
    from blueprints.bible import generate_bible_url, parse_reference
    with app.test_request_context():
        assert parse_reference("Jn 3:16")["book_abbrev"] == "jn"          # Jonas
        assert parse_reference("John 3:16")["book_abbrev"] == "jo"
        assert parse_reference("João 3:16")["book_abbrev"] == "jo"
        assert parse_reference("Rom 8:28")["book_abbrev"] == "rm"
    with app.test_request_context(headers={"Accept-Language": "en"}):
        assert parse_reference("Jn 3:16")["book_abbrev"] == "jo"          # John
        for ref, livro in (("Ps 23", "sl"), ("Psalm 23:1", "sl"), ("1 Cor 13:4", "1co"),
                           ("Song of Solomon 2:4", "ct"), ("Rev 21:4", "ap"), ("Salmos 23", "sl")):
            assert parse_reference(ref)["book_abbrev"] == livro, ref
        assert generate_bible_url("John 3:16") == "/bible/control/jo/3/16"
    r = logged_in_client.get("/api/bible/search", query_string={"q": "John 3:16", "translation": "en_kjv"},
                             headers={"Accept-Language": "en"}).get_json()
    assert r["results"] and r["results"][0]["reference"] == "John 3:16"


def test_section_names_follow_the_interface_language(app):
    """Importar (e os editores) criavam seções "Verse 1"/"Chorus" em
    inglês pra todo mundo, e o editor "VERSO 1"/"REFRÃO" em português pra
    todo mundo. Agora seguem o idioma da interface."""
    import importar_musicas as im
    cho = b"{title: Santo}\n[G]Quem vem\n\n{soc}\n[C]Coro\n{eoc}\n{sob}\nPonte\n{eob}\n"
    with app.test_request_context(headers={"Accept-Language": "en"}):
        assert [s["title"] for s in im.ler("x.cho", cho)[0]["sections"]] == ["Verse 1", "Chorus", "Bridge"]
    with app.test_request_context(headers={"Accept-Language": "pt-BR"}):
        assert [s["title"] for s in im.ler("x.cho", cho)[0]["sections"]] == ["Verso 1", "Refrão", "Ponte"]


def test_service_types_translated_only_on_screen(logged_in_client):
    """Tipos de culto ficam gravados em português (ordens e /api/orders, que o
    site da igreja usa); em inglês só o texto mostrado muda."""
    logged_in_client.post("/api/orders/2099-03-01", json={"tipo": "Culto Dominical", "itens": []})
    en = {"Accept-Language": "en"}
    html = logged_in_client.get("/order/2099-03-01", headers=en).get_data(as_text=True)
    assert '<option value="Culto Dominical" selected>Sunday service</option>' in html
    assert "Sunday service" in logged_in_client.get("/view/order/2099-03-01", headers=en).get_data(as_text=True)
    assert logged_in_client.get("/api/orders/2099-03-01", headers=en).get_json()["tipo"] == "Culto Dominical"
    html_pt = logged_in_client.get("/order/2099-03-01").get_data(as_text=True)
    assert '<option value="Culto Dominical" selected>Culto Dominical</option>' in html_pt


def test_song_presentation_order_saved_and_validated(app, logged_in_client):
    """Ordem de apresentação: o refrão escrito uma vez, repetido na ordem."""
    import songs_store
    form = {"title": "Ordem", "author": "Teste", "sections[]": ["Verso 1", "Refrão", "Verso 2"],
            "texts[]": ["a", "b", "c"], "order": "[0, 1, 2, 1]"}
    sid = logged_in_client.post("/add_song", data=form).get_json()["id"]
    with app.app_context():
        assert songs_store.get_song(sid)["order"] == [0, 1, 2, 1]
    # posição que não existe sai; igual à ordem natural não é guardada
    logged_in_client.post(f"/edit_song/{sid}", data={**form, "order": "[0, 9, 1]"})
    with app.app_context():
        assert songs_store.get_song(sid)["order"] == [0, 1]
    logged_in_client.post(f"/edit_song/{sid}", data={**form, "order": "[0, 1, 2]"})
    with app.app_context():
        assert "order" not in songs_store.get_song(sid)
    # salvar sem o campo não apaga a ordem
    logged_in_client.post(f"/edit_song/{sid}", data={**form, "order": "[2, 1, 0]"})
    sem = {k: v for k, v in form.items() if k != "order"}
    logged_in_client.post(f"/edit_song/{sid}", data=sem)
    with app.app_context():
        assert songs_store.get_song(sid)["order"] == [2, 1, 0]


def test_import_opensong_with_chords_numbered_verses_and_order():
    """OpenSong: arquivo sem extensão, linhas de acorde com "." em cima das
    de letra, [V] com versos numerados (os acordes servem pros dois) e
    <presentation> virando a Ordem no culto."""
    import importar_musicas as im
    xml = """<?xml version="1.0" encoding="UTF-8"?>
<song>
  <title>Amazing Grace</title>
  <author>John Newton</author>
  <presentation>V1 C V2 C</presentation>
  <lyrics>[V]
.G          C       G
1Amazing grace how sweet the sound
2'Twas grace that taught my heart to fear
;comentário que não entra
[C]
.C        G
 My chains are gone
</lyrics>
</song>""".encode()
    m = im.ler("Amazing Grace", xml)[0]       # sem extensão, como na pasta Songs
    assert (m["title"], m["author"]) == ("Amazing Grace", "John Newton")
    assert [s["title"] for s in m["sections"]] == ["Verso 1", "Verso 2", "Refrão"]
    assert m["sections"][0]["text"] == ["G          C       G\nAmazing grace how sweet the sound"]
    assert m["sections"][1]["text"] == ["G          C       G\n'Twas grace that taught my heart to fear"]
    assert m["sections"][2]["text"] == ["C        G\nMy chains are gone"]
    assert m["order"] == [0, 2, 1, 2]
    # .xml também é reconhecido, e o OpenLyrics continua indo pro leitor dele
    assert im.ler("a.xml", xml)[0]["order"] == [0, 2, 1, 2]


def test_imported_section_names_all_in_english(app):
    """Nomes montados por variável (tr(base)) não são vistos pelo teste de
    textos marcados: todos os tipos de seção precisam de inglês."""
    import importar_musicas as im
    with app.test_request_context(headers={"Accept-Language": "en"}):
        for base in set(im._TIPOS.values()) | set(im._TIPOS_OPENSONG.values()):
            if base:
                assert im.tr(base) != base or base in ("Intro", "Tag"), base


def test_import_openlyrics_verse_order():
    import importar_musicas as im
    ol = ('<song xmlns="http://openlyrics.info/namespace/2009/song"><properties><titles><title>T</title></titles>'
          '<verseOrder>v1 c v2 c</verseOrder></properties><lyrics>'
          '<verse name="v1"><lines>um</lines></verse><verse name="c"><lines>refrão</lines></verse>'
          '<verse name="v2"><lines>dois</lines></verse></lyrics></song>').encode()
    assert im.ler("t.xml", ol)[0]["order"] == [0, 1, 2, 1]


_SECOES_EXEMPLO = [
    {"title": "Intro", "text": ["C  G"]},
    {"title": "", "text": ["[Verso 1]\nC\nlinha um\n\n[Refrão]\nF\nrefrão"]},   # 2 seções num texto
    {"title": "Vazia", "text": [""]},                                            # some
    {"title": "Com partitura", "text": ["antes\n🎼 PARTITURA_INTEGRADA_7\ndepois"]},
    {"title": "🎼 PARTITURA_INTEGRADA_9", "text": [""]},
    {"title": "Final", "text": ["G\nfim"]},
]


def test_presented_sections_same_rule_in_python_and_js():
    """sectionIndex das telas é a posição na lista apresentada; o servidor
    (Python) e as páginas (static/js/song_sections.js) precisam contar igual."""
    import json
    import shutil
    import subprocess
    import songs_store
    py = songs_store.secoes_apresentadas(_SECOES_EXEMPLO)
    assert [(s["raw"], s["title"], s["type"]) for s in py] == [
        (0, "Intro", "text"), (1, "Verso 1", "text"), (1, "Refrão", "text"),
        (3, "Com partitura", "mixed"), (4, "🎼 Partitura", "sheet"), (5, "Final", "text")]
    node = shutil.which("node")
    if not node:
        pytest.skip("node não instalado")
    codigo = ("global.window = {}; require('./static/js/song_sections.js');"
              f"console.log(JSON.stringify(window.SongSections.process({json.dumps(_SECOES_EXEMPLO)})));")
    js = json.loads(subprocess.run([node, "-e", codigo], capture_output=True, text=True, check=True).stdout)
    assert js == py


def test_monitor_fallback_uses_presented_section_index(app, client):
    """Reconstrução do que está no ar (sem payload salvo): o índice salvo é
    o da lista apresentada — com [NOME] no texto, antes vinha outra seção."""
    import songs_store
    from models import LyricsState
    from extensions import db
    with app.app_context():
        sid = songs_store.next_song_id()
        songs_store.save_song({"id": sid, "title": "Marcadores", "author": "T", "sections": _SECOES_EXEMPLO})
        st = LyricsState.query.first() or LyricsState()
        st.song_id, st.section_index, st.last_payload = sid, 2, None
        db.session.add(st)
        db.session.commit()
        assert songs_store.secoes_apresentadas(songs_store.get_song(sid)["sections"])[2]["title"] == "Refrão"


def test_unauthenticated_section_route_removed(client):
    """/section/<id>/<n> mandava uma seção pro telão sem login (e nada usava)."""
    assert client.get("/section/1/0").status_code == 404


def test_transpose_keeps_chords_in_their_columns():
    """Trocar o tom (ou o capo do monitor) não pode tirar o acorde de cima
    da sílaba: F#m -> Em encurta, e o acorde seguinte ficava 1 coluna antes."""
    import json
    import shutil
    import subprocess
    node = shutil.which("node")
    if not node:
        pytest.skip("node não instalado")
    codigo = ("global.window = global; require('./static/js/chord_lines.js');"
              "console.log(JSON.stringify(["
              "ChordLines.transposeLine('A        E/G#   F#m  D', -2),"
              "ChordLines.transposeLine('Em C', 2)]));")
    menor, maior = json.loads(subprocess.run([node, "-e", codigo], capture_output=True, text=True, check=True).stdout)
    assert menor == "G        D/F#   Em   C"
    assert maior == "F#m D"   # mais comprido: empurra, mas sempre com 1 espaço



def test_white_and_logo_screens(app, logged_in_client, tmp_path, monkeypatch):
    """Telas neutras: preta, branca e com o logo da igreja. O logo é enviado
    no painel da Agenda; sem logo, pedir a tela com logo dá a preta."""
    import io
    import display_state
    import paths
    from PIL import Image
    monkeypatch.setattr(paths, "IGREJA_DIR", str(tmp_path / "igreja"))
    operator = _operator_socket(app)
    screen = ucontrol_main.socketio.test_client(app)
    screen.emit("identify", {"role": "public"})
    screen.get_received()
    try:
        def ultimo():
            d = [m["args"][0] for m in screen.get_received() if m["name"] == "blackout"][-1]
            return {"active": d["active"], "tipo": d["tipo"]}

        operator.emit("blackout", {"active": True, "tipo": "branca"})
        assert ultimo() == {"active": True, "tipo": "branca"}
        operator.emit("blackout", {"active": True, "tipo": "logo"})   # ainda sem logo
        assert ultimo()["tipo"] == "preta"

        assert ucontrol_main.app.test_client().post("/api/logo-igreja").status_code in (302, 401)  # sem login
        r = logged_in_client.post("/api/logo-igreja", data={"logo": (io.BytesIO(b"nao e imagem"), "x.png")})
        assert r.status_code == 400
        png = io.BytesIO()
        Image.new("RGB", (4000, 1000), "red").save(png, "PNG")
        png.seek(0)
        assert logged_in_client.post("/api/logo-igreja", data={"logo": (png, "logo.png")}).get_json() == {"ok": True}
        servido = ucontrol_main.app.test_client().get("/logo-igreja.png")   # a tela pública não tem login
        assert servido.status_code == 200 and Image.open(io.BytesIO(servido.data)).size == (1920, 480)

        operator.emit("blackout", {"active": True, "tipo": "logo"})
        assert ultimo() == {"active": True, "tipo": "logo"}
        tarde = ucontrol_main.socketio.test_client(app)            # quem abre depois vê a mesma
        tarde.emit("identify", {"role": "public"})
        assert "logo" in [m["args"][0]["telas"]["public"] for m in tarde.get_received() if m["name"] == "blackout"]
        tarde.disconnect()
        assert 'data-tela-neutra="logo"' in logged_in_client.get("/control").get_data(as_text=True)

        assert logged_in_client.post("/api/logo-igreja/remover").get_json() == {"ok": True}
        assert ucontrol_main.app.test_client().get("/logo-igreja.png").status_code == 404
    finally:
        operator.emit("blackout", {"active": False})
        display_state._blackout_tipo = "preta"
        display_state._telas_neutras.update(public=None, monitor=None)
        operator.disconnect()
        screen.disconnect()


def test_backup_includes_church_logo():
    from blueprints import backup
    assert "igreja" in backup.PASTAS


def test_song_info_saved_validated_and_shown(app, logged_in_client):
    """Ficha da música: andamento/compasso/tom original pro monitor,
    copyright/CCLI pro telão. Valores vazios ou fora do lugar não ficam."""
    import songs_store
    form = {"title": "Ficha", "author": "Autor X", "sections[]": ["Verso 1"], "texts[]": ["G\nletra"],
            "info_copyright": " 2019 Editora ", "info_ccli": "1234567", "info_key": "G",
            "info_tempo": "72", "info_time": "4/4"}
    sid = logged_in_client.post("/add_song", data=form).get_json()["id"]
    with app.app_context():
        assert songs_store.get_song(sid)["info"] == {
            "copyright": "2019 Editora", "ccli": "1234567", "key": "G", "tempo": 72, "time": "4/4"}
    view = logged_in_client.get(f"/view/{sid}").get_data(as_text=True)
    assert "© 2019 Editora" in view and "CCLI 1234567" in view
    assert 'value="2019 Editora"' in logged_in_client.get(f"/edit_song/{sid}").get_data(as_text=True)
    assert '"ccli": "1234567"' in logged_in_client.get(f"/lyrics/{sid}").get_data(as_text=True)
    # andamento absurdo sai; salvar sem os campos (outro caminho) mantém a ficha
    logged_in_client.post(f"/edit_song/{sid}", data={**form, "info_tempo": "9000", "info_ccli": ""})
    with app.app_context():
        assert songs_store.get_song(sid)["info"] == {"copyright": "2019 Editora", "key": "G", "time": "4/4"}
    sem = {k: v for k, v in form.items() if not k.startswith("info_")}
    logged_in_client.post(f"/edit_song/{sid}", data=sem)
    with app.app_context():
        assert songs_store.get_song(sid)["info"]["key"] == "G"
    # tudo vazio: sem ficha
    logged_in_client.post(f"/edit_song/{sid}", data={**sem, **{k: "" for k in form if k.startswith("info_")}})
    with app.app_context():
        assert "info" not in songs_store.get_song(sid)


def test_import_reads_song_info_from_opensong_openlyrics_chordpro():
    import importar_musicas as im
    opensong = """<?xml version="1.0"?><song><title>A</title><author>B</author>
<copyright>2001 Ed</copyright><ccli>999</ccli><key>D</key><tempo>Moderate</tempo><time_sig>3/4</time_sig>
<lyrics>[V1]
 letra</lyrics></song>"""
    assert im.ler("A", opensong.encode())[0]["info"] == {"copyright": "2001 Ed", "ccli": "999", "key": "D", "time": "3/4"}
    openlyrics = """<?xml version="1.0"?><song xmlns="http://openlyrics.info/namespace/2009/song" version="0.9">
<properties><titles><title>C</title></titles><copyright>2010 X</copyright><ccliNo>42</ccliNo><tempo type="bpm">90</tempo></properties>
<lyrics><verse name="v1"><lines>letra</lines></verse></lyrics></song>"""
    assert im.ler("c.xml", openlyrics.encode())[0]["info"] == {"copyright": "2010 X", "ccli": "42", "tempo": 90}
    chordpro = "{title: D}\n{copyright: 2020 Y}\n{key: E}\n{tempo: 120}\n{time: 6/8}\n[E]letra"
    assert im.ler("d.cho", chordpro.encode())[0]["info"] == {"copyright": "2020 Y", "key": "E", "tempo": 120, "time": "6/8"}
    assert "info" not in im.ler("e.cho", b"{title: E}\nletra")[0]



def test_neutral_screens_per_screen_public_monitor_or_both(app):
    """Tela preta/branca/logo: o operador escolhe se vale no público, no
    palco ou nos dois; cada tela guarda a sua. Sem `telas`, só o público
    (Stream Deck e páginas antigas)."""
    import display_state
    operator = _operator_socket(app)
    publico = ucontrol_main.socketio.test_client(app)
    publico.emit("identify", {"role": "public"})
    publico.get_received()

    def ultimo():
        return [m["args"][0] for m in publico.get_received() if m["name"] == "blackout"][-1]
    try:
        operator.emit("blackout", {"active": True, "tipo": "branca", "telas": ["monitor"]})
        d = ultimo()
        assert d["telas"] == {"public": None, "monitor": "branca"} and d["active"] is False
        operator.emit("blackout", {"active": True, "tipo": "preta"})            # sem telas: só o público
        assert ultimo()["telas"] == {"public": "preta", "monitor": "branca"}
        assert display_state._blackout_active is True
        palco = ucontrol_main.socketio.test_client(app)                        # palco que abre depois
        palco.emit("identify", {"role": "monitor"})
        assert [m["args"][0]["telas"]["monitor"] for m in palco.get_received() if m["name"] == "blackout"] == ["branca"]
        palco.disconnect()
        operator.emit("blackout", {"active": False, "tipo": "preta", "telas": ["public", "monitor", "x"]})
        assert ultimo()["telas"] == {"public": None, "monitor": None}
    finally:
        display_state._telas_neutras.update(public=None, monitor=None)
        display_state._blackout_active = False
        operator.disconnect()
        publico.disconnect()


def test_neutral_screen_buttons_dont_catch_other_data_tela_buttons(logged_in_client):
    """Na 1.0.9 os botões Preta/Branca/Logo eram achados por [data-tela], que
    o Controle também usa nas telas do aviso e no "Abrir no datashow":
    escolher "Palco" no aviso ligava a tela preta."""
    import pathlib
    js = pathlib.Path("static/js/telas_neutras.js").read_text(encoding="utf-8")
    assert "[data-tela]" not in js and "[data-tela-neutra]" in js
    html = logged_in_client.get("/control").get_data(as_text=True)
    assert 'data-tela-neutra="preta"' in html
    # Sem seletor próprio: seguem o "O que as ações mudam" (eram 3 seletores
    # parecidos e a tela branca ia pro palco achando que ia pro público)
    assert "data-neutra-alvo" not in html and "usar_modo" in js
    assert 'data-tela="preta"' not in html and 'data-tela="monitor"' in html   # o do aviso continua
    for pagina in ("/monitor", "/lyrics/display/public"):   # /img é rota livre
        assert "camada_neutra.js" in logged_in_client.get(pagina).get_data(as_text=True), pagina


def test_atalho_tela_preta_no_palco(app, client):
    import display_state
    from blueprints import atalhos
    with app.test_request_context():
        chave = atalhos.chave()
    try:
        r = client.post("/api/atalho/tela-preta?telas=monitor", headers={"X-UControl-Chave": chave}).get_json()
        assert r["tela_preta"] is True and display_state._telas_neutras == {"public": None, "monitor": "preta"}
        client.post("/api/atalho/tela-preta?telas=monitor", headers={"X-UControl-Chave": chave})
        assert display_state._telas_neutras["monitor"] is None
    finally:
        display_state._telas_neutras.update(public=None, monitor=None)
        display_state._blackout_active = False


def test_last_content_on_air_replaces_pc_screen(app):
    """Tela do PC: o último conteúdo no ar é o que aparece. Letra/foto/etc.
    numa tela tiram o compartilhamento dela; sem tela nenhuma, acaba, e o
    Controle que compartilha é avisado. Telas neutras e aviso não contam."""
    import telao
    from blueprints import screen_share
    controle = _operator_socket(app)
    operador = _operator_socket(app)
    publico = ucontrol_main.socketio.test_client(app)
    palco = ucontrol_main.socketio.test_client(app)
    publico.emit("screen_share_hello", {"role": "public"})
    palco.emit("screen_share_hello", {"role": "monitor"})

    def recebeu(c, nome):
        return [m["args"][0] for m in c.get_received() if m["name"] == nome]
    try:
        telao.set_monitor(None)
        controle.emit("screen_share_start", {"target": "all"})
        for c in (controle, publico, palco):
            c.get_received()
        # Tela preta e aviso por cima: o compartilhamento continua
        operador.emit("blackout", {"active": True, "tipo": "preta", "telas": ["public", "monitor"]})
        operador.emit("blackout", {"active": False, "telas": ["public", "monitor"]})
        operador.emit("set_ticker", {"text": "aviso", "targets": ["public"]})
        assert not recebeu(publico, "screen_share_stop") and screen_share._share["target"] == "all"
        # Foto só no público (modo "Só público"): sai do público, fica no palco
        operador.emit("show_image", {"image_url": "/static/x.png", "exclude_monitor": True})
        assert recebeu(publico, "screen_share_stop") and not recebeu(palco, "screen_share_stop")
        tirada = recebeu(controle, "screen_share_tirada")
        assert [(t["tela"], t["restante"]) for t in tirada] == [("public", "monitor")]
        assert len(tirada[0]["parados"]) == 1   # só a tela pública saiu
        assert screen_share._share["target"] == "monitor"
        # Conteúdo no palco: acabou, e o Controle solta a captura
        operador.emit("show_monitor_content", {"url": "/clock"})
        assert recebeu(palco, "screen_share_stop")
        assert [(t["tela"], t["restante"]) for t in recebeu(controle, "screen_share_tirada")] == [("monitor", None)]
        assert screen_share._share["sid"] is None
        # Compartilhando nos dois, letra nos dois (palco espelhando): acaba
        telao.set_monitor(None)
        controle.emit("screen_share_start", {"target": "all"})
        for c in (controle, publico, palco):
            c.get_received()
        operador.emit("show_image", {"image_url": "/clock"})
        assert recebeu(publico, "screen_share_stop") and recebeu(palco, "screen_share_stop")
        assert recebeu(controle, "screen_share_tirada")[-1]["restante"] is None
    finally:
        screen_share._share.update(sid=None, target=None)
        operador.emit("stop_ticker", {"target": "all"})
        for c in (controle, operador, publico, palco):
            c.disconnect()



def test_public_only_lyrics_keep_pc_screen_on_stage(app):
    """"Só público" manda a seção nova pro palco quando ele já mostra a
    letra — mas com a Tela do PC no palco, ele mostra o PC: fica lá."""
    import telao
    from blueprints import screen_share
    try:
        telao.set_monitor(None)
        telao.set_public("lyrics", "/lyrics/display/public")   # público e palco com a letra
        assert telao.monitor_mostra_letra() is True
        screen_share._share.update(sid="controle-falso", target="all")
        assert telao.monitor_mostra_letra() is False
        screen_share._share.update(target="public")
        assert telao.monitor_mostra_letra() is True
    finally:
        screen_share._share.update(sid=None, target=None)


def test_next_section_with_pc_screen_follows_mode_not_shortcut(app):
    """Letra no ar nos dois, depois Tela do PC nos dois: a seção seguinte em
    "Só público" sai do PC só no público. Antes o atalho "direto pra onde a
    letra está" achava que o palco ainda mostrava a letra e tirava o PC dele."""
    from blueprints import screen_share
    op = _operator_socket(app)
    try:
        op.emit("set_display_mode", {})
        op.emit("stage_content", {"kind": "lyrics", "payload": {"title": "V1", "text": "a", "type": "text"}})
        op.emit("release_staged_content", {"kind": "lyrics"})
        op.emit("screen_share_start", {"target": "all"})
        op.emit("set_display_mode", {"exclude_monitor": True})
        op.emit("stage_content", {"kind": "lyrics", "payload": {"title": "V2", "text": "b", "type": "text"}})
        assert screen_share._share["target"] == "all"      # preparou, não foi direto
        op.emit("release_staged_content", {"kind": "lyrics"})
        assert screen_share._share["target"] == "monitor"  # saiu só do público
    finally:
        op.emit("set_display_mode", {})
        screen_share._share.update(sid=None, target=None)
        op.disconnect()


def test_control_resuming_share_respects_changes_made_while_away(app):
    """Controle que cai e volta retoma o compartilhamento — mas o que mudou
    enquanto estava fora vale: antes, letra liberada nesse meio tempo
    ficava de novo por baixo do PC."""
    from blueprints import screen_share
    op = _operator_socket(app)

    def tiradas(c):
        return [m["args"][0] for m in c.get_received() if m["name"] == "screen_share_tirada"]
    try:
        op.emit("set_display_mode", {})
        # 1) Acabou enquanto estava fora: avisa, não volta
        a = _operator_socket(app)
        a.emit("screen_share_start", {"target": "all"})
        sid_a = screen_share._share["sid"]
        a.disconnect()
        op.emit("show_image", {"image_url": "/clock"})            # letra/relógio nos dois
        assert screen_share._share["sid"] is None
        b = _operator_socket(app)
        b.emit("screen_share_start", {"target": "all", "retomar": True, "sid_anterior": sid_a})
        assert tiradas(b) == [{"tela": None, "restante": None, "parados": []}]
        assert screen_share._share["sid"] is None
        # 2) Diminuiu enquanto estava fora (sobrou o palco): segue o daqui
        b.emit("screen_share_start", {"target": "all"})
        sid_b = screen_share._share["sid"]
        b.disconnect()
        op.emit("set_display_mode", {"exclude_monitor": True})
        op.emit("show_image", {"image_url": "/clock", "exclude_monitor": True})
        assert screen_share._share == {"sid": sid_b, "target": "monitor"}
        c = _operator_socket(app)
        c.emit("screen_share_start", {"target": "all", "retomar": True, "sid_anterior": sid_b})
        assert screen_share._share["target"] == "monitor"
        assert [t["restante"] for t in tiradas(c)] == ["monitor"]   # (parados: telas públicas abertas)
        # 2b) Parou e começou de novo sem cair, depois caiu e voltou sem
        # mudança: retoma (o "parar" de antes não conta)
        d = _operator_socket(app)
        d.emit("screen_share_start", {"target": "all"})
        sid_d = screen_share._share["sid"]
        d.emit("screen_share_stop", {})
        d.emit("screen_share_start", {"target": "all"})
        d.disconnect()
        e = _operator_socket(app)
        e.emit("screen_share_start", {"target": "all", "retomar": True, "sid_anterior": sid_d})
        assert screen_share._share["target"] == "all" and not tiradas(e)
        e.disconnect()
        # 3) Servidor reiniciou (não sabe de nada): retoma como o Controle pede
        screen_share._share.update(sid=None, target=None)
        screen_share._encerrados.clear()
        c.emit("screen_share_start", {"target": "all", "retomar": True, "sid_anterior": "de-antes-de-reiniciar"})
        assert screen_share._share["target"] == "all" and not tiradas(c)
        c.disconnect()
    finally:
        op.emit("set_display_mode", {})
        screen_share._share.update(sid=None, target=None)
        screen_share._encerrados.clear()
        op.disconnect()



def test_neutral_screens_follow_this_computers_mode(app):
    """Botões Preta/Branca/Logo seguem o "O que as ações mudam" deste
    computador, como letra e foto. Sem usar_modo nem telas (Stream Deck),
    só o público, como sempre."""
    import display_state
    op = _operator_socket(app)
    try:
        for modo, esperado in (({}, {"public": "branca", "monitor": "branca"}),
                               ({"exclude_monitor": True}, {"public": "branca", "monitor": None}),
                               ({"monitor_only": True}, {"public": None, "monitor": "branca"})):
            op.emit("set_display_mode", modo)
            op.emit("blackout", {"active": True, "tipo": "branca", "usar_modo": True})
            assert display_state._telas_neutras == esperado, modo
            op.emit("blackout", {"active": False, "telas": ["public", "monitor"]})
        op.emit("set_display_mode", {})
        op.emit("blackout", {"active": True, "tipo": "preta"})          # sem nada: só o público
        assert display_state._telas_neutras == {"public": "preta", "monitor": None}
    finally:
        op.emit("set_display_mode", {})
        display_state._telas_neutras.update(public=None, monitor=None)
        display_state._blackout_active = False
        op.disconnect()


def test_screens_reopened_mid_video_resume_without_sending_orders():
    """Telão e monitor abertos/recarregados com vídeo no ar perguntam ao
    servidor (/video_state) o ponto e se está pausado, e entram ali — sem
    mandar ordem. Antes o monitor mandava "pausar + voltar ao zero" pra
    todas as telas, e o telão recomeçava do zero e tocando."""
    import pathlib
    import re
    for arquivo in ("static/js/pages/monitor.js", "static/js/pages/display_public.js"):
        js = pathlib.Path(arquivo).read_text(encoding="utf-8")
        corpo = re.search(r"function retomarVideo\(urlSalva\) \{(.*?)\n        \}", js, re.S)
        assert corpo, arquivo
        assert "/video_state" in corpo.group(1) and "socket.emit" not in corpo.group(1), arquivo
    monitor = pathlib.Path("static/js/pages/monitor.js").read_text(encoding="utf-8")
    assert "isVideoUrl(state.url1)" in monitor and "retomarVideo(state.url1)" in monitor


def test_video_sync_only_reads_the_clock_on_every_screen(logged_in_client):
    """Tela que abre o vídeo devagar (celular) se acerta sozinha com o
    relógio do servidor (static/js/video_sync.js) — e só lê: mandar ordem
    daqui pararia/pularia o vídeo nas outras telas."""
    import pathlib
    js = pathlib.Path("static/js/video_sync.js").read_text(encoding="utf-8")
    assert "/video_state" in js and "emit(" not in js
    for pagina in ("/lyrics/display/public", "/monitor", "/img"):
        assert "video_sync.js" in logged_in_client.get(pagina).get_data(as_text=True), pagina


def test_stage_sheet_width_never_negative():
    """Retorno de palco desenhando a partitura com a tela ainda sem tamanho
    (quadro escondido do /monitor, janela abrindo): "0 - 20 || 900" dava
    -20 e a partitura saía com largura negativa — só o papel branco, no
    Windows. Agora larguraParaPartitura() e redesenho ao ganhar tamanho."""
    import pathlib
    import re
    js = pathlib.Path("static/js/pages/display.js").read_text(encoding="utf-8")
    assert not re.search(r"clientWidth\s*-\s*20\)\s*\|\|", js)
    assert js.count("larguraParaPartitura(container)") >= 2
    assert "ResizeObserver(redesenharSeMudouLargura)" in js


def test_sync_monitor_gives_stage_the_chords_of_the_lyrics_on_air(app, logged_in_client):
    """Sincronizar monitor com o público na letra: o palco recebe a cifra
    da mesma música e seção, não a página do público (sem acordes)."""
    import display_state
    import telao
    palco = ucontrol_main.socketio.test_client(app)
    palco.emit("identify", {"role": "monitor"})
    antes = display_state._last_lyrics_payload
    antes_telao = (telao._public, telao._monitor)
    try:
        telao.set_public("lyrics", "/lyrics/display/public")
        display_state._last_lyrics_payload = {"songId": 7, "sectionIndex": 2, "mapIndex": 3, "title": "Coro"}
        palco.get_received()
        assert logged_in_client.post("/api/monitor/sync").get_json()["monitors"] >= 1
        urls = [m["args"][0]["url"] for m in palco.get_received() if m["name"] == "display_monitor_content"]
        assert urls == ["/lyrics/display?song_id=7&section=2&host=monitor&passo=3"]
        # Bíblia: a mesma página, que no palco já é a versão dele
        telao.set_public("bible", "/bible/display")
        logged_in_client.post("/api/monitor/sync")
        assert [m["args"][0]["url"] for m in palco.get_received() if m["name"] == "display_monitor_content"] == ["/bible/display"]
    finally:
        display_state._last_lyrics_payload = antes
        telao._public, telao._monitor = antes_telao
        palco.disconnect()



def test_capo_lives_on_the_chord_page_not_on_the_stage_monitor(app, logged_in_client):
    """Capotraste: na cifra de cada músico (/view/<id>, ao lado do Tom), não
    no monitor de palco — uma TV vista pela banda toda."""
    import pathlib
    import songs_store
    with app.app_context():
        sid = songs_store.next_song_id()
        songs_store.save_song({"id": sid, "title": "Capo", "author": "T", "sections": [{"title": "V", "text": ["A D\nletra"]}]})
    view = logged_in_client.get(f"/view/{sid}").get_data(as_text=True)
    assert 'id="capoGrid"' in view and "setCapo(2)" in view
    assert "capo.js" not in logged_in_client.get("/lyrics/display?host=monitor").get_data(as_text=True)
    assert not pathlib.Path("static/js/capo.js").exists()


def test_bible_on_public_chords_on_stage_sections_only_go_to_stage(app):
    """Público na Bíblia (liberada em "Só público"), palco na cifra: tocar
    seções da música muda só o palco — todas elas. Antes a 1ª seção ia só
    pro palco mas marcava "letra e Bíblia juntas" no público, e a 2ª tirava
    a Bíblia do público."""
    import display_state
    import telao
    op = _operator_socket(app)
    lyr = lambda i: {"kind": "lyrics", "payload": {"songId": 1, "sectionIndex": i, "title": f"S{i}", "text": "x", "type": "text"}}
    bib = lambda v: {"kind": "bible", "payload": {"reference": f"João 3:{v}", "text": "Porque Deus",
                                                  "verses": [{"num": v, "text": "Porque Deus"}]}}
    try:
        op.emit("set_display_mode", {})
        op.emit("stop_live_follow", {})
        op.emit("stage_content", lyr(0))
        op.emit("release_staged_content", {"kind": "lyrics"})       # letra nos dois
        op.emit("set_display_mode", {"exclude_monitor": True})
        op.emit("stage_content", bib(16))
        op.emit("release_staged_content", {"kind": "bible"})        # Bíblia só no público
        for i in (1, 2, 3):
            op.emit("stage_content", lyr(i))
            assert telao._public_entry()["kind"] == "bible", f"seção {i}"
        op.emit("stage_content", bib(17))                            # o versículo seguinte continua direto
        assert telao._public_entry()["kind"] == "bible"
    finally:
        op.emit("set_display_mode", {})
        op.emit("stop_live_follow", {})
        op.disconnect()


def test_two_computers_one_on_public_one_on_stage_dont_step_on_each_other(app):
    """Dois PCs: A em "Só público" cuida do telão, B em "Só monitor" cuida
    do palco, na mesma música. Antes a seção que B tocava ia pro telão
    (o atalho "direto pra onde a letra está" ignorava o modo) e o palco
    ficava vazio (congelado como "mostrando a letra" sem estar)."""
    import telao
    lyr = lambda i: {"kind": "lyrics", "payload": {"songId": 1, "sectionIndex": i, "title": f"S{i}", "text": f"t{i}", "type": "text"}}
    A, Bm = _operator_socket(app), _operator_socket(app, "vitor")
    palco = ucontrol_main.socketio.test_client(app)
    palco.emit("identify", {"role": "monitor"})
    try:
        for c in (A, Bm):
            c.emit("stop_live_follow", {})
        telao.set_monitor(None)
        A.emit("set_display_mode", {"exclude_monitor": True})
        Bm.emit("set_display_mode", {"monitor_only": True})

        def no_palco():
            return [m for m in palco.get_received() if m["name"] in ("display_monitor_content", "update_lyrics")]
        A.emit("stage_content", lyr(0))
        A.emit("release_staged_content", {"kind": "lyrics"})
        assert telao._public_entry()["kind"] == "lyrics" and not no_palco()
        Bm.emit("stage_content", lyr(0))
        Bm.emit("release_staged_content", {"kind": "lyrics"})
        assert [m["args"][0].get("url") for m in no_palco()] == ["/lyrics/display?song_id=1&section=0&host=monitor"]
        A.emit("stage_content", lyr(1))                 # A troca de seção: só o telão
        assert display_state_secao() == 1 and not no_palco()
        Bm.emit("stage_content", lyr(2))                # B troca de seção: só o palco
        assert display_state_secao() == 1
        assert [m["args"][0]["sectionIndex"] for m in no_palco() if m["name"] == "update_lyrics"] == [2]
    finally:
        for c in (A, Bm):
            c.emit("set_display_mode", {})
            c.emit("stop_live_follow", {})
            c.disconnect()
        palco.disconnect()


def display_state_secao():
    import display_state
    return (display_state._last_lyrics_payload or {}).get("sectionIndex")


def test_one_operator_public_only_stage_still_follows_the_song(app):
    """Um PC só, em "Só público", com o palco já na música: a seção nova vai
    pro palco também (só acompanha a música) — o que muda com outro PC em
    "Só monitor" não pode tirar isso de quem opera sozinho."""
    import destinos
    destinos._seguindo['monitor'] = True   # palco segue a passagem (o padrão)
    import telao
    lyr = lambda i: {"kind": "lyrics", "payload": {"songId": 1, "sectionIndex": i, "title": f"S{i}", "text": "x", "type": "text"}}
    op = _operator_socket(app)
    palco = ucontrol_main.socketio.test_client(app)
    palco.emit("identify", {"role": "monitor"})
    try:
        op.emit("stop_live_follow", {})
        telao.set_monitor(None)
        op.emit("set_display_mode", {})
        op.emit("stage_content", lyr(0))
        op.emit("release_staged_content", {"kind": "lyrics"})          # letra nos dois
        op.emit("set_display_mode", {"exclude_monitor": True})
        palco.get_received()
        op.emit("stage_content", lyr(1))
        assert [m["args"][0]["sectionIndex"] for m in palco.get_received() if m["name"] == "update_lyrics"] == [1]
    finally:
        op.emit("set_display_mode", {})
        op.emit("stop_live_follow", {})
        op.disconnect()
        palco.disconnect()


def _video_teste(caminho, largura, altura, segundos=2):
    import subprocess
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"testsrc=size={largura}x{altura}:rate=25:duration={segundos}",
                    "-f", "lavfi", "-i", f"sine=duration={segundos}", "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p", str(caminho)], check=True)
    return caminho


def _info_video(caminho):
    import json as _json
    import subprocess
    saida = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,codec_name,width,height",
                            "-of", "json", str(caminho)], capture_output=True, text=True, check=True).stdout
    return _json.loads(saida)["streams"]


def test_video_de_fundo_e_convertido_sem_som_e_no_maximo_full_hd(logged_in_client, tmp_path, monkeypatch):
    """Vídeo de fundo do tema (blueprints/fundos.py): vai pra pasta Fundos já leve pra tocar em loop."""
    import shutil
    import time
    if not shutil.which("ffmpeg"):
        pytest.skip("precisa do ffmpeg")
    from blueprints import fundos
    monkeypatch.setattr(fundos, "_no_pi", lambda: False)
    (tmp_path / "static" / "imagens").mkdir(parents=True)
    monkeypatch.chdir(tmp_path)
    origem = _video_teste(tmp_path / "grande.mov", 2560, 1440)

    with open(origem, "rb") as f:
        r = logged_in_client.post("/api/fundos", data={"video": (f, "Céu estrelado.mov")}, content_type="multipart/form-data")
    assert r.status_code == 202
    nome = r.get_json()["nome"]
    for _ in range(120):
        lista = logged_in_client.get("/api/fundos").get_json()
        if not lista["convertendo"]:
            break
        time.sleep(0.5)
    assert lista["videos"] == [{"url": f"/static/imagens/Fundos/{nome}.mp4", "nome": nome, "arquivo": f"{nome}.mp4"}]
    streams = _info_video(tmp_path / "static" / "imagens" / "Fundos" / f"{nome}.mp4")
    assert [s["codec_type"] for s in streams] == ["video"]          # sem som
    assert streams[0]["codec_name"] == "h264"
    assert (streams[0]["width"], streams[0]["height"]) == (1920, 1080)


def test_video_de_fundo_no_pi_fica_em_720p(tmp_path):
    from blueprints import fundos
    comando = fundos.comando_ffmpeg("ffmpeg", "a.mp4", "b.mp4", no_pi=True)
    assert "min(1280,iw)" in " ".join(comando) and "-an" in comando


def test_video_de_fundo_recusa_outro_arquivo_e_exige_login(client, logged_in_client, tmp_path, monkeypatch):
    import io
    (tmp_path / "static" / "imagens").mkdir(parents=True)
    monkeypatch.chdir(tmp_path)
    r = logged_in_client.post("/api/fundos", data={"video": (io.BytesIO(b"oi"), "foto.png")}, content_type="multipart/form-data")
    assert r.status_code == 400 and "vídeo" in r.get_json()["erro"]
    logged_in_client.get("/logout")
    assert client.get("/api/fundos").status_code in (302, 401)


def test_telao_publico_tem_camada_de_fundo_separada_da_galeria(app, client, logged_in_client):
    import songs_store
    html = client.get("/lyrics/display/public").get_data(as_text=True)
    assert 'id="bg-video"' in html and 'id="bg-escurecer"' in html and 'id="media-video"' in html
    with app.app_context():
        existentes = songs_store.load_songs()
        song_id = songs_store.get_next_id(existentes)
        songs_store.save_songs(existentes + [{"id": song_id, "title": "Fundo", "author": "",
                                              "sections": [{"title": "Verso", "text": ["la la"]}]}])
    try:
        tela = logged_in_client.get(f"/lyrics/{song_id}").get_data(as_text=True)
        assert 'id="tema-videos"' in tela and 'id="tema-escurecer"' in tela
    finally:
        with app.app_context():
            songs_store.save_songs(existentes)


# ── Temas do telão (temas_store.py, blueprints/temas.py) ──────────────────

def _limpar_temas(app):
    import temas_store
    from models import Tema
    with app.app_context():
        for t in Tema.query.all():
            temas_store.apagar(t.id)
        temas_store.definir_padrao(None)


def test_tema_normaliza_valores_estranhos():
    import temas_store
    dados = temas_store.normalizar({
        "fundo": {"type": "gradient", "css": "linear-gradient(red, blue); background: url(x)"},
        "texto": {"fonte": "comic", "cor": "vermelho", "tamanho_max": 99, "alinhamento": "torto", "negrito": 0, "margem": "7"},
    })
    assert dados["fundo"] == temas_store.FUNDO_PADRAO              # degradê com CSS injetado não passa
    t = dados["texto"]
    assert t["fonte"] == "arial" and t["cor"] == "#ffffff" and t["alinhamento"] == "centro"
    assert t["tamanho_max"] == 20 and t["negrito"] is False and t["margem"] == 7
    assert temas_store.normalizar_fundo({"type": "video", "url": "javascript:alert(1)"}) is None
    assert temas_store.normalizar_fundo({"type": "image", "url": "/static/imagens/a.jpg", "escurecer": 200}) == \
        {"type": "image", "url": "/static/imagens/a.jpg", "escurecer": 80}


def test_tema_prioridade_musica_culto_padrao(app):
    import orders_store
    import temas_store
    _limpar_temas(app)
    with app.app_context():
        padrao = temas_store.salvar("Padrão azul", {"fundo": {"type": "color", "color": "#000033"}, "texto": {"cor": "#ffff00"}})
        culto = temas_store.salvar("Culto", {"fundo": {"type": "color", "color": "#330000"}, "texto": {"fonte": "georgia"}})
        musica = temas_store.salvar("Música", {"fundo": {"type": "color", "color": "#003300"}, "texto": {"maiusculas": True}})
        assert temas_store.resolver(None)["fundo"] == temas_store.FUNDO_PADRAO   # sem nada: o visual de sempre
        temas_store.definir_padrao(padrao["id"])
        assert temas_store.resolver(None)["texto"]["cor"] == "#ffff00"
        orders_store.save_order("2031-05-04", {"tipo": "Culto", "tema_telao": culto["id"]})
        assert temas_store.resolver(None, "2031-05-04")["texto"]["fonte"] == "georgia"
        assert temas_store.resolver({"tema_id": musica["id"]}, "2031-05-04")["texto"]["maiusculas"] is True
        # Fundo solto na música (formato antigo): troca só o fundo, a letra fica com o tema do culto
        solto = temas_store.resolver({"type": "color", "color": "#123456"}, "2031-05-04")
        assert solto["fundo"] == {"type": "color", "color": "#123456"} and solto["texto"]["fonte"] == "georgia"
        # Apagar o tema do culto: o culto volta pro padrão
        temas_store.apagar(culto["id"])
        assert temas_store.resolver(None, "2031-05-04")["texto"]["cor"] == "#ffff00"
        assert "tema_telao" not in orders_store.get_order("2031-05-04")
        orders_store.save_order("2031-05-04", {})
    _limpar_temas(app)


def test_salvar_ordem_sem_o_campo_nao_apaga_o_tema_do_culto(app):
    import orders_store
    import temas_store
    _limpar_temas(app)
    with app.app_context():
        tema = temas_store.salvar("Culto", {})
        orders_store.save_order("2031-06-01", {"tipo": "Culto", "tema_telao": tema["id"]})
        orders_store.save_order("2031-06-01", {"tipo": "Culto", "dirigente": "Ana"})   # tela que não conhece o campo
        assert orders_store.get_order("2031-06-01")["tema_telao"] == tema["id"]
        orders_store.save_order("2031-06-01", {"tipo": "Culto", "tema_telao": None})   # o seletor em "Tema padrão"
        assert "tema_telao" not in orders_store.get_order("2031-06-01")
        orders_store.save_order("2031-06-01", {})
    _limpar_temas(app)


def test_api_de_temas_e_tema_no_telao(app, logged_in_client):
    import display_state
    _limpar_temas(app)
    r = logged_in_client.post("/api/temas", json={"nome": "Noite", "fundo": {"type": "color", "color": "#101010"},
                                                  "texto": {"cor": "#00ff00", "posicao": "base"}})
    assert r.status_code == 201
    tema = r.get_json()["tema"]
    assert logged_in_client.post("/api/temas", json={"nome": "  "}).status_code == 400
    assert logged_in_client.post("/api/temas/padrao", json={"id": tema["id"]}).get_json()["padrao"] == tema["id"]
    lista = logged_in_client.get("/api/temas").get_json()
    assert lista["padrao"] == tema["id"] and [t["nome"] for t in lista["temas"]] == ["Noite"]

    # A letra vai pro telão já com o tema resolvido; editar o tema avisa o telão na hora
    operador = _operator_socket(app)
    tela = ucontrol_main.socketio.test_client(app)
    operador.emit("update_lyrics", {"title": "Verso", "text": "la la", "type": "text", "songId": 1, "theme": None})
    assert display_state._last_lyrics_payload["tema"]["texto"]["posicao"] == "base"
    tela.get_received()
    r = logged_in_client.put(f"/api/temas/{tema['id']}", json={"nome": "Noite", "fundo": {"type": "color", "color": "#101010"},
                                                              "texto": {"cor": "#ff0000"}})
    assert r.status_code == 200
    avisos = [m["args"][0] for m in tela.get_received() if m["name"] == "tema_telao"]
    assert avisos and avisos[-1]["texto"]["cor"] == "#ff0000"
    assert logged_in_client.get("/temas").status_code == 200
    operador.disconnect()
    tela.disconnect()
    assert logged_in_client.delete(f"/api/temas/{tema['id']}").get_json()["ok"]
    assert logged_in_client.get("/api/temas").get_json()["padrao"] is None
    _limpar_temas(app)


def test_fontes_do_tema_iguais_no_python_e_no_js():
    import re
    import temas_store
    js = open("static/js/tema_render.js", encoding="utf-8").read()
    for chave, css in temas_store.FONTES.items():
        assert re.search(rf'{chave}: "{re.escape(css)}"', js), chave


def test_apagar_video_de_fundo(logged_in_client, tmp_path, monkeypatch):
    (tmp_path / "static" / "imagens" / "Fundos").mkdir(parents=True)
    (tmp_path / "static" / "imagens" / "Fundos" / "ceu.mp4").write_bytes(b"x")
    monkeypatch.chdir(tmp_path)
    assert logged_in_client.delete("/api/fundos/..%2F..%2Fmain.py").status_code == 404
    assert logged_in_client.delete("/api/fundos/ceu.mp4").get_json()["ok"]
    assert not (tmp_path / "static" / "imagens" / "Fundos" / "ceu.mp4").exists()


def test_transicao_do_tema(app):
    import temas_store
    assert temas_store.normalizar_transicao({"tipo": "explosao", "duracao": 99999}) == {"tipo": "nenhuma", "duracao": 2000}
    assert temas_store.normalizar_transicao({"tipo": "fade", "duracao": "700"}) == {"tipo": "fade", "duracao": 700}
    _limpar_temas(app)
    with app.app_context():
        assert temas_store.resolver(None)["transicao"] == temas_store.TRANSICAO_PADRAO   # sem tema: troca na hora, como sempre
        tema = temas_store.salvar("Suave", {"transicao": {"tipo": "zoom", "duracao": 800}})
        assert temas_store.resolver({"tema_id": tema["id"]})["transicao"] == {"tipo": "zoom", "duracao": 800}
    _limpar_temas(app)


def test_tema_da_biblia(app, client, logged_in_client):
    import temas_store
    _limpar_temas(app)
    assert client.get("/api/temas/biblia").get_json() == {"tema": None}       # sem tema: o visual de sempre
    assert 'id="bg-layer"' in client.get("/bible/display").get_data(as_text=True)
    tema = logged_in_client.post("/api/temas", json={"nome": "Versículos", "texto": {"fonte": "georgia"}}).get_json()["tema"]
    operador = _operator_socket(app)
    tela = ucontrol_main.socketio.test_client(app)
    tela.get_received()
    assert logged_in_client.post("/api/temas/biblia", json={"id": tema["id"]}).get_json()["biblia"] == tema["id"]
    avisos = [m["args"][0] for m in tela.get_received() if m["name"] == "tema_biblia"]
    assert avisos and avisos[-1]["tema"]["texto"]["fonte"] == "georgia"
    assert client.get("/api/temas/biblia").get_json()["tema"]["nome"] == "Versículos"
    assert logged_in_client.get("/api/temas").get_json()["biblia"] == tema["id"]
    assert client.post("/api/temas/biblia", json={"id": None}).status_code in (302, 401)   # trocar exige login
    with app.app_context():
        temas_store.apagar(tema["id"])
        assert temas_store.biblia_id() is None
    operador.disconnect()
    tela.disconnect()
    _limpar_temas(app)


def test_fundo_proprio_de_uma_parte_da_musica(app):
    import temas_store
    _limpar_temas(app)
    with app.app_context():
        tema = temas_store.salvar("Base", {"fundo": {"type": "color", "color": "#111111"}})
        refrao = {"type": "video", "url": "/static/imagens/Fundos/luz.mp4", "escurecer": 20}
        musica = {"tema_id": tema["id"], "secoes": {"Refrão": refrao, "Ponte": {"type": "javascript"}}}
        assert temas_store.resolver(musica, None, "Verso 1")["fundo"] == {"type": "color", "color": "#111111"}
        assert temas_store.resolver(musica, None, " refrão ")["fundo"] == refrao        # sem diferença de maiúscula/espaço
        assert temas_store.resolver(musica, None, "Ponte")["fundo"] == {"type": "color", "color": "#111111"}  # inválido: ignora
        # Só as partes, sem tema da música: o resto segue o padrão
        assert temas_store.resolver({"secoes": {"Refrão": refrao}}, None, "Refrão")["fundo"] == refrao
        assert temas_store.resolver({"secoes": {"Refrão": refrao}}, None, "Verso")["fundo"] == temas_store.FUNDO_PADRAO
    _limpar_temas(app)


def test_pacote_leva_temas_e_fundos(app, logged_in_client, tmp_path, monkeypatch):
    import io
    import songs_store
    import temas_store
    _limpar_temas(app)
    (tmp_path / "static" / "imagens" / "Fundos").mkdir(parents=True)
    (tmp_path / "static" / "imagens" / "Fundos" / "luz.mp4").write_bytes(b"video")
    (tmp_path / "static" / "imagens" / "ceu.jpg").write_bytes(b"jpg")
    monkeypatch.chdir(tmp_path)
    with app.app_context():
        tema = temas_store.salvar("Noite", {"fundo": {"type": "image", "url": "/static/imagens/ceu.jpg"}})
        existentes = songs_store.load_songs()
        song_id = songs_store.get_next_id(existentes)
        songs_store.save_songs(existentes + [{"id": song_id, "title": "Luz do Mundo", "author": "Teste",
            "sections": [{"title": "Refrão", "text": ["Luz"]}],
            "theme": {"tema_id": tema["id"], "secoes": {"Refrão": {"type": "video", "url": "/static/imagens/Fundos/luz.mp4"}}}}])
    r = logged_in_client.post("/api/pacote/exportar", json={"musicas": [song_id]})
    assert r.status_code == 200
    pacote = r.data

    # Em "outro computador": sem o tema, sem a música e sem os arquivos
    with app.app_context():
        temas_store.apagar(tema["id"])
        songs_store.save_songs(existentes)
    (tmp_path / "static" / "imagens" / "Fundos" / "luz.mp4").unlink()
    (tmp_path / "static" / "imagens" / "ceu.jpg").unlink()

    d = logged_in_client.post("/api/pacote/analisar", data={"arquivo": (io.BytesIO(pacote), "p.zip")},
                              content_type="multipart/form-data").get_json()
    assert d["manifest"]["formato"] == 2 and d["temas"] == [{"ref": tema["id"], "nome": "Noite", "status": "novo"}]
    assert d["avulsos"] == 2
    feito = logged_in_client.post("/api/pacote/importar", json={"token": d["token"], "escolhas": {}}).get_json()
    assert feito["temas"] == 1 and feito["musicas_novas"] == 1 and feito["arquivos"] == 2
    assert (tmp_path / "static" / "imagens" / "Fundos" / "luz.mp4").read_bytes() == b"video"
    assert (tmp_path / "static" / "imagens" / "ceu.jpg").exists()
    with app.app_context():
        novo = [t for t in temas_store.listar() if t["nome"] == "Noite"][0]
        musica = [s for s in songs_store.load_songs() if s["title"] == "Luz do Mundo"][0]
        assert musica["theme"]["tema_id"] == novo["id"] and "Refrão" in musica["theme"]["secoes"]
        # Importar de novo: tudo igual, nada muda
    d2 = logged_in_client.post("/api/pacote/analisar", data={"arquivo": (io.BytesIO(pacote), "p.zip")},
                               content_type="multipart/form-data").get_json()
    assert d2["temas"][0]["status"] == "igual" and d2["musicas"][0]["status"] == "igual"
    with app.app_context():
        songs_store.save_songs(existentes)
    _limpar_temas(app)


def _limpar_slides(app):
    import display_state
    from models import ConjuntoSlides
    from extensions import db
    with app.app_context():
        ConjuntoSlides.query.delete()
        db.session.commit()
    display_state._avisos_payload = None
    if display_state._current_display_mode == "avisos":
        display_state._current_display_mode = "blank"


def test_slides_passando_sozinhos(app, client, logged_in_client):
    """Os antigos Avisos em slides: um conjunto que passa sozinho em loop."""
    import display_state
    _limpar_temas(app)
    _limpar_slides(app)
    assert client.get("/slides").status_code in (302, 401)
    assert logged_in_client.get("/avisos").headers["Location"].endswith("/slides")   # endereço antigo
    lista = logged_in_client.get("/api/slides").get_json()["conjuntos"]
    assert [c["nome"] for c in lista] == ["Avisos"]                     # sempre existe um
    avisos = lista[0]
    tema = logged_in_client.post("/api/temas", json={"nome": "Avisos", "transicao": {"tipo": "fade", "duracao": 600}}).get_json()["tema"]
    salvo = logged_in_client.put(f"/api/slides/{avisos['id']}", json={
        "nome": "Avisos", "tema_id": tema["id"], "segundos": 999, "embaralhar": 1,
        "slides": ["Sejam bem-vindos!", {"tipo": "texto", "texto": "  "}, {"tipo": "texto", "texto": "Culto de oração\nquarta, 19h30"}],
    }).get_json()["conjunto"]
    assert salvo["slides"] == [{"tipo": "texto", "texto": "Sejam bem-vindos!"}, {"tipo": "texto", "texto": "Culto de oração\nquarta, 19h30"}]
    assert salvo["segundos"] == 120 and salvo["automatica"] and salvo["embaralhar"]

    tela = ucontrol_main.socketio.test_client(app)
    tela.get_received()
    assert logged_in_client.post(f"/api/slides/{avisos['id']}/exibir").get_json()["ok"]
    recebido = [m["args"][0] for m in tela.get_received() if m["name"] == "avisos_exibir"][-1]
    assert recebido["telas"][0]["texto"] == "Sejam bem-vindos!" and recebido["tema"]["transicao"]["tipo"] == "fade"
    assert recebido["slides"] == ["Sejam bem-vindos!", "Culto de oração\nquarta, 19h30"]     # texto: lite e histórico
    atual = client.get("/api/current-display").get_json()          # telão recarregado continua os slides
    assert atual["mode"] == "avisos" and len(atual["telas"]) == 2
    assert logged_in_client.get("/api/telao-status").get_json()["live"]["label"] == "Slides · Avisos"

    # Editar com os slides no ar manda de novo; passando sozinho, "próximo" não vale
    logged_in_client.put(f"/api/slides/{avisos['id']}", json={"nome": "Avisos", "slides": ["Só um"], "segundos": 5})
    assert [m["args"][0]["slides"] for m in tela.get_received() if m["name"] == "avisos_exibir"][-1] == ["Só um"]
    assert logged_in_client.post("/api/slides/passo", json={"direcao": 1}).status_code == 409
    logged_in_client.post("/api/slides/parar")
    assert any(m["name"] == "avisos_parar" for m in tela.get_received())
    assert display_state._current_display_mode == "blank"
    logged_in_client.put(f"/api/slides/{avisos['id']}", json={"nome": "Avisos", "slides": []})
    assert logged_in_client.post(f"/api/slides/{avisos['id']}/exibir").status_code == 400   # sem slide, não exibe
    assert logged_in_client.post("/api/slides", json={"nome": " "}).status_code == 400       # sem nome, não salva
    tela.disconnect()
    _limpar_slides(app)
    _limpar_temas(app)


def test_slides_lista_na_mao(app, client, logged_in_client):
    """Diretoria: lista dividida em telas, passada na mão pela página, pelo
    Stream Deck e mostrada como texto na versão simples."""
    import display_state
    import lite_estado
    from blueprints import atalhos
    _limpar_slides(app)
    nomes = [[f"Cargo {n}", f"Pessoa {n}"] for n in range(1, 8)]
    criado = logged_in_client.post("/api/slides", json={
        "nome": "Diretoria 2026", "automatica": False,
        "slides": [{"tipo": "lista", "titulo": "Diretoria 2026", "por_tela": 3, "linhas": nomes + [["", ""]]},
                   {"tipo": "texto", "texto": "Obrigado!"}],
    })
    assert criado.status_code == 201
    c = criado.get_json()["conjunto"]
    assert c["automatica"] is False and len(c["slides"][0]["linhas"]) == 7     # linha vazia some

    tela = ucontrol_main.socketio.test_client(app)
    tela.get_received()
    assert logged_in_client.post(f"/api/slides/{c['id']}/exibir", json={"pos": 1}).get_json()["ok"]
    p = [m["args"][0] for m in tela.get_received() if m["name"] == "avisos_exibir"][-1]
    assert [t.get("parte") for t in p["telas"]] == ["1/3", "2/3", "3/3", None]
    assert [len(t["linhas"]) for t in p["telas"][:3]] == [3, 3, 1] and p["pos"] == 1
    assert p["telas"][2]["completar"] == 2 and "completar" not in p["telas"][0]   # mesma altura na última
    assert p["slides"][0] == "Diretoria 2026 (1/3)\nCargo 1: Pessoa 1\nCargo 2: Pessoa 2\nCargo 3: Pessoa 3"
    assert logged_in_client.get("/api/telao-status").get_json()["live"]["label"] == "Slides · Diretoria 2026 · 2/4"

    # Próximo pela página; na última tela não dá a volta
    assert logged_in_client.post("/api/slides/passo", json={"direcao": 1}).get_json()["pos"] == 2
    assert [m["args"][0] for m in tela.get_received() if m["name"] == "slides_ir"] == [{"pos": 2}]
    with app.test_request_context():
        assert lite_estado.estado("publico")["avisos"] == ["Diretoria 2026 (3/3)\nCargo 7: Pessoa 7"]   # versão simples: só a tela atual
    # Stream Deck: próximo/anterior passam os slides
    with app.app_context():
        chave = atalhos.chave()
    assert client.get(f"/api/atalho/proximo?chave={chave}").get_json()["em"] == "slides"
    assert client.get(f"/api/atalho/proximo?chave={chave}").get_json()["pos"] == 3      # parou na última
    assert display_state._avisos_payload["pos"] == 3
    client.get(f"/api/atalho/anterior?chave={chave}")
    assert display_state._avisos_payload["pos"] == 2
    st = logged_in_client.get("/api/telao-status").get_json()
    assert st["slides"] == {"id": c["id"], "nome": "Diretoria 2026", "pos": 2, "total": 4, "automatica": False}

    # Apagar o que está no ar tira do telão
    assert logged_in_client.delete(f"/api/slides/{c['id']}").get_json()["ok"]
    assert display_state._current_display_mode == "blank"
    tela.disconnect()
    _limpar_slides(app)


def test_slides_store_normaliza_e_divide():
    import slides_store
    lista = slides_store.normalizar_slide({"tipo": "lista", "titulo": " T ", "por_tela": 99,
                                           "linhas": [{"rotulo": "A", "valor": "B"}, ["", "Só nome"], "lixo", ["x" * 300, ""]]})
    assert lista == {"tipo": "lista", "titulo": "T", "por_tela": 15, "aos_poucos": False,
                     "linhas": [["A", "B"], ["", "Só nome"], ["x" * 120, ""]]}
    assert slides_store.normalizar_slide({"tipo": "lista", "titulo": "", "linhas": [["", ""]]}) is None
    assert slides_store.normalizar_slide({"tipo": "outro", "texto": "vira texto"}) == {"tipo": "texto", "texto": "vira texto"}
    telas = slides_store.telas({"slides": [lista]})
    assert len(telas) == 1 and telas[0]["parte"] == ""
    assert slides_store.texto_simples(telas[0]) == "T\nA: B\nSó nome\n" + "x" * 120


def test_formatacao_de_palavras_na_letra(app, logged_in_client):
    import re
    import songs_store
    from letra_formato import limpar
    assert limpar("Santo é o **Senhor** e a *graça*") == "Santo é o Senhor e a graça"
    assert limpar("{amarelo}**Jesus**{/} e {grande}{#ffcc00}Aleluia{/}{/}") == "Jesus e Aleluia"
    assert limpar("*") == "*" and limpar("  *     C") == "  *     C"          # marcador sozinho fica
    assert limpar("{desconhecida}x{/}") == "{desconhecida}x{/}"               # só nomes da lista
    # As mesmas cores/tamanhos no JS e no Python
    import letra_formato
    js = open("static/js/letra_formato.js", encoding="utf-8").read()
    assert set(re.findall(r"(\w+): '#[0-9a-f]{6}'", js)) == set(letra_formato.CORES)
    # Visualização da música: sem as marcações
    with app.app_context():
        existentes = songs_store.load_songs()
        song_id = songs_store.get_next_id(existentes)
        songs_store.save_songs(existentes + [{"id": song_id, "title": "Formato", "author": "",
                                              "sections": [{"title": "Verso", "text": ["Grande é o **Senhor**\n{amarelo}Santo{/}"]}]}])
    try:
        html = logged_in_client.get(f"/view/{song_id}").get_data(as_text=True)
        assert "Senhor" in html and "**Senhor**" not in html and "{amarelo}" not in html
    finally:
        with app.app_context():
            songs_store.save_songs(existentes)


# Tema no formato da API do Holyrics (README do holyrics/API-Server, seção "Theme")
_TEMA_HOLYRICS = {
    "id": "123", "name": "Culto Domingo",
    "background": {"type": "color", "id": "212121", "opacity": 100}, "base_color": "FFFFFF",
    "font": {"name": "Merriweather", "bold": True, "italic": False, "size": 10.0, "color": "F5F5F5", "line_spacing": 0.3},
    "align": {"horizontal": "left", "vertical": "bottom", "margin": {"top": 3.0, "right": 6.0, "bottom": 3.0, "left": 6.0}},
    "effect": {"outline_color": "404040", "outline_weight": 30.0, "brightness_weight": 10.0,
               "shadow_color": "101010", "shadow_x_weight": 0.0, "shadow_y_weight": 5.0},
    "shape_fill": {"type": "box", "enabled": True, "color": "00000080", "corner": 20},
    "settings": {"uppercase": True},
}


def test_converter_tema_do_holyrics():
    from holyrics_temas import converter
    tema, avisos = converter(_TEMA_HOLYRICS)
    t = tema["texto"]
    assert tema["nome"] == "Culto Domingo" and tema["fundo"] == {"type": "color", "color": "#212121"}
    assert t["fonte"] == "merriweather" and t["negrito"] and t["cor"] == "#f5f5f5" and t["maiusculas"]
    assert t["tamanho_max"] == 5.5 and t["entrelinhas"] == 1.3            # 10% da altura -> 5,6 vw (meio em meio)
    assert (t["alinhamento"], t["posicao"], t["margem"]) == ("esquerda", "base", 6)
    assert (t["contorno"], t["contorno_cor"], t["sombra"], t["sombra_cor"]) == (3, "#404040", True, "#101010")
    assert (t["caixa"], t["caixa_cor"], t["caixa_opacidade"], t["caixa_arredondada"]) == (True, "#000000", 50, 2)
    assert avisos == ["brilho"]
    # Fundo com opacidade sobre a cor base; imagem/vídeo não vem
    meio, _ = converter({**_TEMA_HOLYRICS, "background": {"type": "color", "id": "000000", "opacity": 50}})
    assert meio["fundo"]["color"] == "#808080"
    video, avisos = converter({**_TEMA_HOLYRICS, "background": {"type": "my_video", "id": "9"}})
    assert video["fundo"] == {"type": "color", "color": "#000000"} and "fundo" in avisos


def test_importar_temas_do_holyrics_pela_api(app, logged_in_client):
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer
    import temas_store
    _limpar_temas(app)
    pedidos = []

    class HolyricsFalso(BaseHTTPRequestHandler):
        def do_POST(self):
            pedidos.append(self.path)
            ok = "token=certo" in self.path and self.path.startswith("/api/GetThemes")
            corpo = {"status": "ok", "data": [_TEMA_HOLYRICS, {**_TEMA_HOLYRICS, "name": "Natal"}]} if ok \
                else {"status": "error", "error": "invalid token"}
            self.send_response(200 if ok else 401)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(corpo).encode())

        def log_message(self, *a):
            pass

    servidor = HTTPServer(("127.0.0.1", 0), HolyricsFalso)
    threading.Thread(target=servidor.serve_forever, daemon=True).start()
    endereco = f"127.0.0.1:{servidor.server_port}"
    try:
        r = logged_in_client.post("/api/temas/holyrics/buscar", json={"endereco": endereco, "token": "errado"})
        assert r.status_code == 400 and "token" in r.get_json()["erro"]
        r = logged_in_client.post("/api/temas/holyrics/buscar", json={"endereco": "127.0.0.1:1", "token": "x"})
        assert r.status_code == 400 and "conectou" in r.get_json()["erro"]
        with app.app_context():
            temas_store.salvar("Natal", {})
        achados = logged_in_client.post("/api/temas/holyrics/buscar", json={"endereco": endereco, "token": "certo"}).get_json()["temas"]
        assert [(t["nome"], t["existe"]) for t in achados] == [("Culto Domingo", False), ("Natal", True)]
        feito = logged_in_client.post("/api/temas/holyrics/importar", json={"temas": achados}).get_json()
        assert feito["importados"] == 2
        nomes = sorted(t["nome"] for t in logged_in_client.get("/api/temas").get_json()["temas"])
        assert nomes == ["Culto Domingo", "Natal"]          # "Natal" foi substituído, não duplicado
    finally:
        servidor.shutdown()
    assert logged_in_client.get("/temas").status_code == 200
    _limpar_temas(app)


def test_divisao_de_slide_so_no_publico(app, logged_in_client):
    import songs_store
    from letra_formato import sem_divisao
    assert sem_divisao("Linha 1\n||\nLinha 2\n  ||  \nLinha 3") == "Linha 1\nLinha 2\nLinha 3"
    assert sem_divisao("a || b") == "a || b"                     # só a linha sozinha divide
    assert sem_divisao("Linha 1\r\n||\r\nLinha 2") == "Linha 1\nLinha 2"   # letra colada do Windows (\r\n)
    with app.app_context():
        existentes = songs_store.load_songs()
        song_id = songs_store.get_next_id(existentes)
        songs_store.save_songs(existentes + [{"id": song_id, "title": "Divisão", "author": "",
                                              "sections": [{"title": "Verso", "text": ["Parte um\n||\nParte dois"]}]}])
    try:
        html = logged_in_client.get(f"/view/{song_id}").get_data(as_text=True)   # visualização: seção inteira, sem "||"
        assert "Parte um" in html and "Parte dois" in html and "||" not in html.split("Parte um")[1].split("Parte dois")[0]
        assert "letra_formato.js" in logged_in_client.get(f"/lyrics/{song_id}").get_data(as_text=True)
    finally:
        with app.app_context():
            songs_store.save_songs(existentes)


def test_cifras_seguem_a_ordem_no_culto(app, logged_in_client):
    import songs_store
    musica = {"id": 1, "title": "T", "author": "", "order": [0, 1, 2, 1, 1, 99],
              "sections": [{"title": "Verso 1", "text": ["AAA"]}, {"title": "Coro", "text": ["CCC"]}, {"title": "Verso 2", "text": ["BBB"]}]}
    na_ordem = songs_store.musica_na_ordem(musica)
    assert [s["title"] for s in na_ordem["sections"]] == ["Verso 1", "Coro", "Verso 2", "Coro", "Coro"]   # 99 não existe: ignora
    assert na_ordem["ordem_titulos"] == ["Verso 1", "Coro", "Verso 2", "Coro", "Coro"]
    assert [s["title"] for s in musica["sections"]] == ["Verso 1", "Coro", "Verso 2"]                     # não mexe na original
    assert songs_store.musica_na_ordem({**musica, "order": None})["sections"] == musica["sections"]
    with app.app_context():
        existentes = songs_store.load_songs()
        song_id = songs_store.get_next_id(existentes)
        songs_store.save_songs(existentes + [{**musica, "id": song_id, "title": "Ordem", "order": [0, 1, 2, 1, 1]}])
    try:
        html = logged_in_client.get(f"/view/{song_id}").get_data(as_text=True)
        corpo = html.split("Verso 1 → Coro")[1]                     # depois da linha "Ordem:"
        posicoes = [corpo.find(t) for t in ("AAA", "CCC", "BBB")]
        assert posicoes == sorted(posicoes) and corpo.count("CCC") == 3
    finally:
        with app.app_context():
            songs_store.save_songs(existentes)


def test_token_csrf_nao_vence_por_tempo():
    """08/11: o celular com a página das fotos aberta havia mais de 1 h teve
    todo envio recusado (400, token vencido) — "Erro no envio"."""
    import main
    app = main.create_app({'SQLALCHEMY_DATABASE_URI': 'sqlite:///:memory:', 'TESTING': True})
    assert app.config['WTF_CSRF_TIME_LIMIT'] is None


# --- Limite de tentativas de login (blueprints/auth.py) -------------------

def test_login_bloqueia_mesmo_trocando_x_forwarded_for(client):
    """Antes o limite usava o X-Forwarded-For que o próprio visitante manda:
    trocando o cabeçalho a cada tentativa, nunca era bloqueado."""
    from blueprints import auth
    auth.tentativas_login_por_ip.clear()
    for i in range(auth.LOGIN_MAX_TENTATIVAS):
        client.post("/login", data={"username": "x", "password": "errada"},
                    headers={"X-Forwarded-For": f"10.0.0.{i}", "CF-Connecting-IP": "200.1.2.3"})
    r = client.post("/login", data={"username": "x", "password": "errada"},
                    headers={"X-Forwarded-For": "10.9.9.9", "CF-Connecting-IP": "200.1.2.3"}, follow_redirects=True)
    assert "Muitas tentativas".encode() in r.data
    # outro visitante (outro endereço real) não é afetado
    r = client.post("/login", data={"username": "x", "password": "errada"},
                    headers={"CF-Connecting-IP": "200.9.9.9"}, follow_redirects=True)
    assert "incorretos".encode() in r.data
    auth.tentativas_login_por_ip.clear()


def test_login_na_rede_local_nao_aceita_cabecalho_falso():
    """Na rede local (conexão direta, sem o cloudflared), CF-Connecting-IP é
    ignorado: vale o endereço da conexão."""
    from types import SimpleNamespace
    from blueprints.auth import _obter_ip_cliente
    lan = SimpleNamespace(environ={"REMOTE_ADDR": "192.168.0.20"}, headers={"CF-Connecting-IP": "1.2.3.4"})
    assert _obter_ip_cliente(lan) == "192.168.0.20"
    tunel = SimpleNamespace(environ={"REMOTE_ADDR": "127.0.0.1"}, headers={"CF-Connecting-IP": "1.2.3.4"})
    assert _obter_ip_cliente(tunel) == "1.2.3.4"


def test_salvar_a_ordem_avisa_as_paginas_abertas(app, logged_in_client):
    """Pedido de 15/11: mudou a ordem do culto, as outras páginas abertas
    (painel, /view, agenda) recarregam sozinhas. O aviso leva só a data —
    vai também pras páginas públicas, sem o conteúdo da ordem."""
    pagina = ucontrol_main.socketio.test_client(app)   # sem login, como a /view
    pagina.get_received()
    try:
        r = logged_in_client.post('/api/orders/2099-03-01', json={'tipo': 'Culto', 'itens': [{'anyText': 'Oração'}]})
        assert r.status_code == 200
        avisos = [m['args'][0] for m in pagina.get_received() if m['name'] == 'ordens_mudaram']
        assert avisos == [{'datas': ['2099-03-01']}]
        logged_in_client.delete('/api/orders/2099-03-01')
        avisos = [m['args'][0] for m in pagina.get_received() if m['name'] == 'ordens_mudaram']
        assert avisos == [{'datas': ['2099-03-01']}]
    finally:
        pagina.disconnect()


def test_paginas_que_mostram_a_ordem_recebem_o_aviso(client, logged_in_client):
    for c, path in ((client, '/view'), (client, '/agenda'), (logged_in_client, '/order'),
                    (logged_in_client, '/agenda/dashboard'), (logged_in_client, '/control')):
        assert 'js/ordens_ao_vivo.js' in c.get(path).get_data(as_text=True), path


def test_slides_lista_aos_poucos(app, client, logged_in_client):
    """Lista com "uma linha por clique": começa no título, cada Próximo
    revela mais uma linha (mesmo 'grupo': o telão não refaz a transição)."""
    import display_state
    import lite_estado
    import slides_store
    _limpar_slides(app)
    linhas = [["Dízimos", "R$ 12.340,00"], ["Ofertas", "R$ 3.210,50"], ["Total", "R$ 15.550,50"]]
    telas = slides_store.telas({"slides": [slides_store.normalizar_slide(
        {"tipo": "lista", "titulo": "Outubro", "linhas": linhas, "aos_poucos": True})]})
    assert [t["mostrar"] for t in telas] == [0, 1, 2, 3] and {t["grupo"] for t in telas} == {"0.1"}
    assert slides_store.texto_simples(telas[0]) == "Outubro"
    assert slides_store.texto_simples(telas[2]) == "Outubro\nDízimos: R$ 12.340,00\nOfertas: R$ 3.210,50"

    c = logged_in_client.post("/api/slides", json={"nome": "Relatório", "automatica": True, "embaralhar": True, "slides": [
        {"tipo": "lista", "titulo": "Outubro", "linhas": linhas, "aos_poucos": True}]}).get_json()["conjunto"]
    assert c["slides"][0]["aos_poucos"] is True
    logged_in_client.post(f"/api/slides/{c['id']}/exibir")
    assert display_state._avisos_payload["embaralhar"] is False      # embaralhar desmontaria a lista

    logged_in_client.put(f"/api/slides/{c['id']}", json={**c, "automatica": False})
    logged_in_client.post(f"/api/slides/{c['id']}/exibir")
    logged_in_client.post("/api/slides/passo", json={"direcao": 1})
    with app.test_request_context():
        assert lite_estado.estado("publico")["avisos"] == ["Outubro\nDízimos: R$ 12.340,00"]
    logged_in_client.post("/api/slides/parar")
    _limpar_slides(app)

