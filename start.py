"""Start the local database, import the snapshot, and serve the question page."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import time
from urllib.error import URLError
from urllib.request import urlopen

from storage import DEFAULT_URL, ROOT, Graph


def healthy(url):
    try:
        with urlopen(url, timeout=2) as response:
            return response.status == 200
    except (OSError, URLError):
        return False


def start_neo4j(distribution, java, runtime, url, bolt_port=7689):
    if healthy(url):
        return None
    distribution = distribution.resolve()
    runtime = runtime.resolve()
    conf = runtime / "conf"
    conf.mkdir(parents=True, exist_ok=True)
    web = runtime / "web"
    web.mkdir(exist_ok=True)
    temp = runtime / "tmp"
    temp.mkdir(exist_ok=True)
    for archive in (distribution / "web").glob("neo4j-browser*.zip"):
        installed = web / archive.name
        if not installed.is_file() or installed.stat().st_size != archive.stat().st_size:
            shutil.copy2(archive, installed)
    settings = [
        "server.default_listen_address=127.0.0.1",
        f"server.http.listen_address=127.0.0.1:{url.rsplit(':', 1)[1]}",
        f"server.bolt.listen_address=127.0.0.1:{bolt_port}",
        f"server.bolt.advertised_address=127.0.0.1:{bolt_port}",
        f"server.http.advertised_address=127.0.0.1:{url.rsplit(':', 1)[1]}",
        "dbms.security.auth_enabled=false",
        "dbms.usage_report.enabled=false",
        "server.memory.pagecache.size=128m",
    ]
    (conf / "neo4j.conf").write_text("\n".join(settings) + "\n", encoding="utf-8")
    for name in ("server-logs.xml", "user-logs.xml"):
        (conf / name).write_bytes((distribution / "conf" / name).read_bytes())
    with (runtime / "console.log").open("ab") as log:
        proc = subprocess.Popen([
            java, "-Xms256m", "-Xmx768m", "-Dfile.encoding=UTF-8", f"-Djava.io.tmpdir={temp}",
            "-cp", str(distribution / "lib" / "*"), "org.neo4j.server.CommunityEntryPoint",
            f"--home-dir={runtime}", f"--config-dir={conf}",
        ], cwd=runtime, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    for attempt in range(100):
        if healthy(url):
            return proc
        if proc.poll() is not None:
            break
        time.sleep(0.3)
    if proc.poll() is None:
        proc.terminate()
    raise RuntimeError(f"Neo4j 启动失败，日志位于 {runtime / 'console.log'}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path(os.getenv("KG_SOURCE_PATH", Path(__file__).resolve().parent)))
    existing_runtime = ROOT.parent.parent / "work" / "四大名著运行"
    default_runtime = existing_runtime if (existing_runtime / "data").is_dir() else ROOT / ".runtime"
    parser.add_argument("--runtime", type=Path, default=default_runtime)
    parser.add_argument("--neo4j", default=DEFAULT_URL)
    parser.add_argument("--java", default=r"C:\Program Files\Microsoft\jdk-17.0.15.6-hotspot\bin\java.exe")
    parser.add_argument("--port", type=int, default=8011)
    parser.add_argument("--bolt-port", type=int, default=7689)
    parser.add_argument("--db-only", action="store_true")
    parser.add_argument("--open", action="store_true", help="启动完成后打开页面")
    args = parser.parse_args()
    page = f"http://127.0.0.1:{args.port}"
    if not args.db_only and healthy(page + "/api/stats"):
        if args.open:
            import webbrowser
            webbrowser.open(page)
        print(f"四大名著知识图谱 {page}", flush=True)
        return
    url = args.neo4j.rstrip("/")
    proc = start_neo4j(
        args.source / "neo4j-kg" / "neo4j-community-5.26.33",
        args.java, args.runtime, url, args.bolt_port,
    )
    if args.db_only:
        print(f"Neo4j {url}", flush=True)
        return
    try:
        import json
        from app import serve

        graph = Graph(url)
        graph.install(json.loads((ROOT / "数据" / "图谱.json").read_text(encoding="utf-8")))
        serve(graph, args.port, open_page=args.open, source=args.source)
    finally:
        if proc is not None:
            proc.terminate()


if __name__ == "__main__":
    main()

