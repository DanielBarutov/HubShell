async def test_map_layout_validation_and_legacy_workstation_updates(
    api_context, workstation_payload
) -> None:
    client, headers = api_context.client, api_context.headers
    base = "/api/v1/workstations"
    first = (
        await client.post(
            base, json={**workstation_payload("map-pc-1"), "position": 1}, headers=headers
        )
    ).json()
    second = (
        await client.post(
            base, json={**workstation_payload("map-pc-2"), "position": 2}, headers=headers
        )
    ).json()
    assert first["map_position"] is None

    positions = [
        {"workstation_id": first["id"], "x": 1, "y": 2},
        {"workstation_id": second["id"], "x": 4, "y": 3},
    ]
    assert (
        await client.put(f"{base}/map-layout", json={"positions": positions})
    ).status_code == 401
    assert (
        await client.put(f"{base}/map-layout", json={"positions": positions}, headers=headers)
    ).status_code == 204

    overlapping = [{**positions[0], "x": 2}, {**positions[1], "x": 4, "y": 4}]
    assert (
        await client.put(f"{base}/map-layout", json={"positions": overlapping}, headers=headers)
    ).status_code == 409
    invalid = [{**positions[0], "y": 0.5}]
    assert (
        await client.put(f"{base}/map-layout", json={"positions": invalid}, headers=headers)
    ).status_code == 422

    updated = await client.put(
        f"{base}/{first['id']}",
        headers=headers,
        json={"name": "Переименованный ПК", "position": 1},
    )
    assert updated.status_code == 200
    assert updated.json()["map_position"] == {"x": 1, "y": 2}
    listed = {seat["id"]: seat for seat in (await client.get(base, headers=headers)).json()}
    assert listed[first["id"]]["position"] == 1
    assert listed[first["id"]]["map_position"] == {"x": 1, "y": 2}
    assert listed[second["id"]]["map_position"] == {"x": 4, "y": 3}
