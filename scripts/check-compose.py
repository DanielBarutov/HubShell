"""Validate both Compose configurations without containers or local secrets."""

import json
import os
import subprocess
from pathlib import Path


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    environment = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith(("GAMECLUB_", "STEAM_GUEST_", "HUBSHELL_"))
    }
    images = {
        f"HUBSHELL_{component}_IMAGE": (
            f"ghcr.io/danielbarutov/hubshell/{component.lower().replace('_', '-')}"
            f"@sha256:{digit * 64}"
        )
        for component, digit in [("BACKEND", "a"), ("FRONTEND", "b"), ("STEAM_GUEST", "c")]
    }
    environment.update(images)
    environment.update(
        {
            key: "validation-only"
            for key in (
                "GAMECLUB_DB_PASSWORD",
                "GAMECLUB_JWT_SECRET",
                "GAMECLUB_DEV_OPERATOR_PASSWORD",
                "GAMECLUB_DEVICE_BOOTSTRAP_TOKEN",
                "GAMECLUB_GRAFANA_ADMIN_PASSWORD",
                "GAMECLUB_V2_SNAPSHOT_SIGNING_KEY_ID",
                "GAMECLUB_V2_SNAPSHOT_SIGNING_PRIVATE_KEY_B64",
                "STEAM_GUEST_DB_PASSWORD",
                "STEAM_GUEST_MASTER_KEY",
                "STEAM_GUEST_ADMIN_KEY",
                "STEAM_GUEST_STATION_KEY_PEPPER",
            )
        }
    )

    def config_for(
        filename: str | list[str], extra: dict[str, str] | None = None
    ) -> dict:
        files = [filename] if isinstance(filename, str) else filename
        for item in files:
            source = (root / item).read_text()
            assert "!reset" not in source and "!override" not in source
        result = subprocess.run(
            [
                "docker",
                "compose",
                "--env-file",
                "/dev/null",
                *(arg for item in files for arg in ("-f", item)),
                "config",
                "--format",
                "json",
            ],
            cwd=root,
            env={**environment, **(extra or {})},
            check=True,
            capture_output=True,
            text=True,
        )
        return json.loads(result.stdout)

    config = config_for("compose.deploy.yml")
    local = config_for("compose.local.yml")
    for stack in (local, config):
        for service_name in (
            "v2-server-outbox",
            "v2-client-facts",
            "v2-confirmed-analytics",
            "backend-http",
            "backend-grpc",
        ):
            service_environment = stack["services"][service_name]["environment"]
            assert service_environment["PROMETHEUS_DISABLE_CREATED_SERIES"] == "true"
    assert set(local["services"]) == set(config["services"])
    assert local["name"] == "gameshell"  # Preserve existing Linux developer volumes.
    assert "build" in local["services"]["frontend"]
    assert "build" in local["services"]["backend-http"]
    assert all("extends" not in service for service in config["services"].values())
    for name, service in local["services"].items():
        deployed = config["services"][name]
        for key in ("command", "depends_on", "healthcheck", "restart"):
            local_value = service.get(key)
            deploy_value = deployed.get(key)
            if (name, key) == ("postgres", "command"):
                assert local_value == [
                    "postgres",
                    "-c",
                    "shared_preload_libraries=pg_stat_statements",
                ]
                assert deploy_value is None
                continue
            if (name, key) == ("redis", "command"):
                assert local_value == ["redis-server", "--appendonly", "yes"]
                assert deploy_value == [*local_value, "--appendfsync", "always"]
                continue
            if (name, key) == ("backend-http", "command"):
                local_value, deploy_value = local_value.copy(), deploy_value.copy()
                for stack, command, host in (
                    (local, local_value, None),
                    (config, deploy_value, "127.0.0.1"),
                ):
                    frontend = stack["services"]["frontend"]
                    proxy_ip = frontend["networks"]["operator-proxy"]["ipv4_address"]
                    option = command.index("--forwarded-allow-ips")
                    expected = proxy_ip if host is None else f"{proxy_ip},{host}"
                    assert command[option + 1] == expected, (stack["name"], expected)
                    del command[option : option + 2]
            assert deploy_value == local_value, (name, key)
    bot_env = {
        "GAMECLUB_BOT_OCCUPANCY_TOKENS": "validation-only-occupancy",
        "GAMECLUB_BOT_AUTH_TOKENS": "validation-only-auth",
        "GAMECLUB_BOT_AUTH_JWT_SECRET": "validation-only-jwt",
        "GAMECLUB_BOT_MAX_STAFF_TOKEN": "validation-only-staff",
        "GAMECLUB_BOT_MAX_STAFF_CHAT_ID": "12345",
        "GAMECLUB_BOT_MAX_STAFF_USER_IDS": "[12345]",
    }
    bot_config = config_for("compose.deploy.yml", bot_env)
    for name, value in bot_env.items():
        assert bot_config["services"]["backend-http"]["environment"][name] == value
        for service_name, service in bot_config["services"].items():
            if service_name != "backend-http":
                assert name not in service.get("environment", {}), (service_name, name)
    lan = config_for(
        "compose.deploy.yml",
        {
            "HUBSHELL_BIND_HOST": "192.168.0.21",
        },
    )
    assert all(
        p["host_ip"] == "192.168.0.21"
        for service in lan["services"].values()
        for p in service.get("ports", [])
    )
    lan_command = lan["services"]["backend-http"]["command"]
    assert (
        lan_command[lan_command.index("--forwarded-allow-ips") + 1]
        == "172.30.251.2,192.168.0.21"
    )
    assert config["name"] == "hubshell"
    for deployment, host in ((config, "127.0.0.1"), (lan, "192.168.0.21")):
        (port,) = deployment["services"]["grafana"]["ports"]
        assert (port["host_ip"], port["published"], port["target"]) == (host, "3300", 3000)
        (port,) = deployment["services"]["kafka-ui"]["ports"]
        assert (port["host_ip"], port["published"], port["target"]) == (host, "3301", 8080)
    for stack in (local, config):
        kafka_ui = stack["services"]["kafka-ui"]
        assert kafka_ui["image"] == "ghcr.io/kafbat/kafka-ui:v1.5.1"
        kafka_environment = kafka_ui["environment"]
        assert kafka_environment["KAFKA_CLUSTERS_0_BOOTSTRAPSERVERS"] == "kafka:9092"
        assert kafka_environment["KAFKA_CLUSTERS_0_READONLY"] == "true"
        assert "DYNAMIC_CONFIG_ENABLED" not in kafka_environment
        assert kafka_ui["depends_on"]["kafka"]["condition"] == "service_healthy"
        assert kafka_ui["healthcheck"] == {
            "test": [
                "CMD",
                "wget",
                "--no-verbose",
                "--tries=1",
                "--spider",
                "http://localhost:8080/actuator/health",
            ],
            "interval": "10s",
            "timeout": "5s",
            "retries": 10,
            "start_period": "30s",
        }
        assert kafka_ui["restart"] == "unless-stopped"
    (port,) = local["services"]["kafka-ui"]["ports"]
    assert (port["host_ip"], port["published"], port["target"]) == ("127.0.0.1", "3301", 8080)
    local_custom = config_for("compose.local.yml", {"GAMECLUB_KAFKA_UI_PORT": "4301"})
    (port,) = local_custom["services"]["kafka-ui"]["ports"]
    assert (port["host_ip"], port["published"], port["target"]) == ("127.0.0.1", "4301", 8080)
    assert all("build" not in service for service in config["services"].values())
    assert all(volume["name"].startswith("hubshell_") for volume in config["volumes"].values())
    assert config["services"]["backend-http"]["image"] == images["HUBSHELL_BACKEND_IMAGE"]
    assert config["services"]["backend-http"]["environment"]["GAMECLUB_CLIENT_RELEASE_ROOT"] == (
        "/var/lib/hubshell/client-releases"
    )
    assert config["services"]["backend-http"]["environment"][
        "GAMECLUB_CLIENT_RELEASE_PUBLIC_KEY"
    ] == ("/var/lib/hubshell/client-releases/trusted-public-key.pem")
    assert any(
        mount["source"] == "gameclub-client-releases" and mount.get("read_only") is True
        for mount in config["services"]["backend-http"]["volumes"]
    )
    assert config["services"]["frontend"]["image"] == images["HUBSHELL_FRONTEND_IMAGE"]
    assert config["services"]["steam-guest-server"]["image"] == images["HUBSHELL_STEAM_GUEST_IMAGE"]
    assert all(
        port["host_ip"] == "127.0.0.1"
        for service in config["services"].values()
        for port in service.get("ports", [])
    )
    assert not config["services"]["postgres"].get("ports")
    assert not config["services"]["redis"].get("ports")
    assert not config["services"]["kafka"].get("ports")

    host = "192.168.0.21"
    live = config_for(
        ["compose.deploy.yml", "compose.live.yml"], {"HUBSHELL_BIND_HOST": host}
    )
    assert live["name"] == "hubshell"
    assert all(
        "build" not in service and "extends" not in service
        for service in live["services"].values()
    )
    slots = [
        f"{base}-{suffix}"
        for base in (
            "backend-http",
            "backend-grpc",
            "frontend",
            "steam-guest-server",
            "steam-guest-worker",
            "worker",
            "analytics-worker",
            "meter-worker",
            "scheduler",
            "v2-server-outbox",
            "v2-client-facts",
            "v2-confirmed-analytics",
        )
        for suffix in ("a", "b")
    ]
    assert set(live["services"]) == set(lan["services"]) | set(slots) | {
        "edge-proxy", "steam-guest-init",
    }
    for name, base in lan["services"].items():
        for key in ("image", "command", "ports", "networks", "volumes"):
            assert live["services"][name].get(key) == base.get(key), (name, key)

    edge = live["services"]["edge-proxy"]
    assert edge["image"] == "haproxy:3.0-alpine"
    assert {
        (port["host_ip"], port["published"], port["target"])
        for port in edge["ports"]
    } == {
        (host, "8100", 8100),
        (host, "3100", 3100),
        (host, "51051", 51051),
        (host, "8200", 8200),
        ("127.0.0.1", "8404", 8404),
    }
    assert set(edge["networks"]) == {
        "default",
        "live-admin",
        "operator-proxy-a",
        "operator-proxy-b",
    }
    assert edge["networks"]["default"] == {}
    assert edge["networks"]["live-admin"]["ipv4_address"] == "172.30.254.2"
    assert edge["networks"]["operator-proxy-a"]["ipv4_address"] == "172.30.252.4"
    assert edge["networks"]["operator-proxy-b"]["ipv4_address"] == "172.30.253.4"
    assert {
        (mount["source"], mount["target"], mount.get("read_only"))
        for mount in edge["volumes"]
    } == {
        ("hubshell-live-proxy", "/etc/haproxy/live", None),
        (
            str(root / "deploy/live/haproxy.cfg"),
            "/usr/local/etc/haproxy/haproxy.cfg.template",
            True,
        ),
        (
            str(root / "deploy/live/entrypoint.sh"),
            "/usr/local/bin/live-entrypoint.sh",
            True,
        ),
    }
    assert {
        name: live["networks"][name]["ipam"]["config"][0]["subnet"]
        for name in ("operator-proxy-a", "operator-proxy-b", "live-admin")
    } == {
        "operator-proxy-a": "172.30.252.0/29",
        "operator-proxy-b": "172.30.253.0/29",
        "live-admin": "172.30.254.0/29",
    }
    assert all("ports" not in live["services"][slot] for slot in slots)
    for slot in slots:
        image_key = (
            "HUBSHELL_FRONTEND_IMAGE"
            if slot.startswith("frontend-")
            else "HUBSHELL_STEAM_GUEST_IMAGE"
            if slot.startswith(("steam-guest-server-", "steam-guest-worker-"))
            else "HUBSHELL_BACKEND_IMAGE"
        )
        assert live["services"][slot]["image"] == images[image_key], slot

    base_steam = lan["services"]["steam-guest-server"]
    steam_env = {
        **base_steam["environment"],
        "STEAM_GUEST_INIT_SCHEMA": "false",
        "STEAM_GUEST_ENABLE_BACKGROUND_WORKER": "false",
    }
    for suffix in ("a", "b"):
        steam = live["services"][f"steam-guest-server-{suffix}"]
        for key in ("image", "pull_policy", "depends_on", "healthcheck", "restart"):
            assert steam.get(key) == base_steam.get(key), (suffix, key)
        assert steam["environment"] == steam_env, suffix
        worker = live["services"][f"steam-guest-worker-{suffix}"]
        for key in ("image", "pull_policy", "depends_on", "healthcheck", "restart"):
            assert worker.get(key) == base_steam.get(key), (suffix, key)
        assert worker["environment"] == {
            **steam_env, "STEAM_GUEST_ENABLE_BACKGROUND_WORKER": "true",
        }, suffix
        assert worker["networks"] == {"default": {}}
        assert not worker.get("ports")
    init = live["services"]["steam-guest-init"]
    assert init["image"] == images["HUBSHELL_STEAM_GUEST_IMAGE"]
    assert init["pull_policy"] == base_steam["pull_policy"]
    assert init["depends_on"] == base_steam["depends_on"]
    assert init["environment"] == {
        **steam_env,
        "STEAM_GUEST_INIT_SCHEMA": "true",
        "STEAM_GUEST_EXIT_AFTER_INIT": "true",
    }
    assert init["restart"] == "no" and init["networks"] == {"default": {}}
    assert not init.get("ports")

    static_ips = {
        "frontend-a": ("operator-proxy-a", "172.30.252.2"),
        "backend-http-a": ("operator-proxy-a", "172.30.252.3"),
        "backend-grpc-a": ("operator-proxy-a", "172.30.252.5"),
        "steam-guest-server-a": ("operator-proxy-a", "172.30.252.6"),
        "frontend-b": ("operator-proxy-b", "172.30.253.2"),
        "backend-http-b": ("operator-proxy-b", "172.30.253.3"),
        "backend-grpc-b": ("operator-proxy-b", "172.30.253.5"),
        "steam-guest-server-b": ("operator-proxy-b", "172.30.253.6"),
    }
    for name, (net, ip) in static_ips.items():
        nets = live["services"][name]["networks"]
        assert nets["default"] == {} and nets[net]["ipv4_address"] == ip, name

    for suffix, prefix, proxy_ip in (
        ("a", "172.30.252", "172.30.252.4"),
        ("b", "172.30.253", "172.30.253.4"),
    ):
        net = f"operator-proxy-{suffix}"
        http = live["services"][f"backend-http-{suffix}"]
        assert http["networks"][net]["aliases"] == ["operator-api"]
        command = http["command"]
        assert command[command.index("--forwarded-allow-ips") + 1] == (
            f"{prefix}.2,{proxy_ip},{host}"
        )
        assert live["services"][f"backend-grpc-{suffix}"]["environment"][
            "GAMECLUB_GRPC_MAX_CONNECTION_AGE_MS"
        ] == "1800000"
        (mount,) = live["services"][f"frontend-{suffix}"]["volumes"]
        assert (mount["source"], mount["target"], mount["read_only"]) == (
            str(root / "deploy/live/frontend-slot.conf"),
            "/etc/nginx/conf.d/default.conf",
            True,
        )

    proxy_cfg = (root / "deploy/live/haproxy.cfg").read_text()
    for section in (
        "frontend public_http",
        "frontend public_frontend",
        "frontend public_grpc",
        "frontend public_steam",
        "backend http_slots",
        "backend frontend_slots",
        "backend grpc_slots",
        "backend steam_slots",
    ):
        assert section in proxy_cfg, section
    assert "stats socket 172.30.254.2:8404" in proxy_cfg
    assert "__W_A__" in proxy_cfg and "__W_B__" in proxy_cfg
    assert "resolvers" not in proxy_cfg and "init-addr none" not in proxy_cfg
    for backend, a_addr, b_addr in (
        ("http_slots", "172.30.252.3:8100", "172.30.253.3:8100"),
        ("frontend_slots", "172.30.252.2:80", "172.30.253.2:80"),
        ("grpc_slots", "172.30.252.5:51051", "172.30.253.5:51051"),
        ("steam_slots", "172.30.252.6:8200", "172.30.253.6:8200"),
    ):
        section = proxy_cfg.split(f"backend {backend}\n", 1)[1].split("\n\n", 1)[0]
        assert f"server slot-a {a_addr} check weight __W_A__" in section, backend
        assert f"server slot-b {b_addr} check weight __W_B__" in section, backend
    assert "option forwardfor if-none" not in proxy_cfg
    for section in ("frontend public_http", "frontend public_frontend", "frontend public_steam"):
        assert f"{section}\n" in proxy_cfg
        assert "option forwardfor\n" in proxy_cfg.split(f"{section}\n", 1)[1].split("\n\n", 1)[0], section
    entrypoint = root / "deploy/live/entrypoint.sh"
    assert os.access(entrypoint, os.X_OK)
    entrypoint_text = entrypoint.read_text()
    assert "invalid live slot" in entrypoint_text
    assert "/usr/local/etc/haproxy/haproxy.cfg.template" in entrypoint_text
    assert "> /tmp/haproxy.cfg" in entrypoint_text
    assert "-f /tmp/haproxy.cfg" in entrypoint_text
    print(
        "Local/deploy Compose: services, dependencies, digest images, "
        "ports and named volumes verified."
    )
    print("Live overlay: proxy, slots, static networks and HAProxy template verified.")


if __name__ == "__main__":
    main()
