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

    def config_for(filename: str, extra: dict[str, str] | None = None) -> dict:
        source = (root / filename).read_text()
        assert "!reset" not in source and "!override" not in source
        result = subprocess.run(
            [
                "docker",
                "compose",
                "--env-file",
                "/dev/null",
                "-f",
                filename,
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
    print(
        "Local/deploy Compose: services, dependencies, digest images, "
        "ports and named volumes verified."
    )


if __name__ == "__main__":
    main()
