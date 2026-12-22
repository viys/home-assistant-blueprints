"""Behavior checks for the TP_WGZBA remote temperature blueprint."""

from functools import partial
import unittest

from tests.common.single_source_checks import SingleSourceChecks, single_source
from tests.common.entity_discovery import NUMBERED_ENTITY_IDS, assert_entity_id_compatibility


PRIVATE_MODE = "select.target_remote_property_linkage_remote_temp_bind"
PRIVATE_VALUE = "number.target_remote_property_linkage_remote_temp"
OFFICIAL_MODE = "select.target_temperature_sensor_select"
OFFICIAL_VALUE = "number.target_external_temperature_input"
PRIVATE_MODES = ("bound", "remote_bound", "local_offline", "remote_recovered")


def private_mqtt_source():
    """Bind the single-source blueprint to the private Z2M converter entities."""
    # Official converter controls are absent so discovery must use the private pair.
    run = single_source(RemoteTemperatureTests.cases[0], "mqtt")
    run.devices["target"]["model"] = "TP-WGZBA"
    run.entity_map["target"] = [PRIVATE_MODE, PRIVATE_VALUE]
    run.set_state(PRIVATE_MODE, "remote_bound")
    run.set_state(PRIVATE_VALUE, "20", "°C", min=0, max=35, step=0.01)
    return run


class RemoteTemperatureTests(SingleSourceChecks, unittest.TestCase):
    """Run the shared single-source scenarios for this blueprint."""

    cases = (("remote_temperature_link_tp_wgzba.yaml", "TP-WGZBA",
              "Zigbee thermostat panel", 0x7009),)

    def test_source_mode_discovery_is_independent_of_entity_names(self):
        """Use the shared numbering/localization matrix for updates and mode-enable events."""
        # The diagnostic raw enum contract must survive localized IDs on the selected device.
        def exercise(run, entity_ids):
            """Send one source update and enable the renamed diagnostic mode entity."""
            # Dispatch through the actual event filter rather than calling the recovery action directly.
            run.fire("source_temperature")
            mode = entity_ids["sensor.target_temperature_source_mode"]
            old = run.set_state(mode, "internal_sensor", device_class="enum")
            run.fire("source_temperature")
            new = run.set_state(mode, "external_sensor", device_class="enum")
            run.dispatch_state(mode, old, new)

        assert_entity_id_compatibility(self, partial(single_source, self.cases[0]), exercise, "target",
                                       expected_actions=["zha.set_zigbee_cluster_attribute"] * 2)

    def test_localized_mode_sensor_controls_sync(self):
        """Detect the mode sensor by its raw state regardless of its ID."""
        # Replace the fixture mode entity with a localized ID.
        run = single_source(self.cases[0])
        mode = "sensor.target_temperaturquelle"
        run.entity_map["target"][0] = mode
        off = run.set_state(mode, "internal_sensor", device_class="enum")
        run.fire("source_temperature")
        self.assertEqual(run.calls, [])

        on = run.set_state(mode, "external_sensor", device_class="enum")
        run.dispatch_state(mode, off, on)
        self.assertEqual(len(run.calls), 1)
        run.fire("source_temperature")
        self.assertEqual(len(run.calls), 2)

    def test_mode_sensor_must_belong_to_target(self):
        """A mode sensor from another device cannot enable temperature writes."""
        # The target exposes only its legacy switch while another device enters external mode.
        run = single_source(self.cases[0])
        run.entity_map["target"][0] = "switch.target_external_temperature_sensor"
        mode = "sensor.other_device"
        run.entity_map["other"] = [mode]
        off = run.set_state(mode, "internal_sensor", device_class="enum")
        on = run.set_state(mode, "external_sensor", device_class="enum")
        run.dispatch_state(mode, off, on)
        run.fire("source_temperature")
        self.assertEqual(run.calls, [])

    def test_unavailable_mode_does_not_fall_back_to_switch(self):
        """Pause synchronization while the diagnostic state is unavailable."""
        # The English legacy switch is still on and must be ignored.
        run = single_source(self.cases[0])
        run.entity_map["target"].append("switch.target_external_temperature_sensor")
        run.set_state(run.entity_map["target"][0], "unavailable", device_class="enum")
        run.fire("source_temperature")
        self.assertEqual(run.calls, [])

    def test_mqtt_model_description_does_not_block_model_id_dispatch(self):
        """Stable MQTT model IDs identify the thermostat when converter text changes."""
        # Official and private converters publish different descriptive model strings.
        for description in ("Zigbee thermostat panel", "TP-WGZBA",
                            "Floor heating thermostat with SONOFF private 0xFC11 cluster", None):
            run = single_source(self.cases[0], "mqtt")
            run.devices["target"]["model"] = description
            run.fire("source_temperature")
            self.assertEqual(run.calls[0]["target"]["entity_id"], OFFICIAL_VALUE)


class PrivateConverterTests(unittest.TestCase):
    """Cover the local Z2M converter's remote-temperature bind and value entities."""

    def test_private_entities_receive_converted_source_updates(self):
        """Write the private number when official converter controls are absent."""
        # Unit conversion stays the same; only the destination entity IDs change.
        for value, unit, expected in (("20", "°C", 20), ("68", "°F", 20), ("293.15", "K", 20)):
            with self.subTest(unit=unit):
                run = private_mqtt_source()
                run.set_state("sensor.source", value, unit)
                run.fire("source_temperature")
                self.assertEqual(run.calls, [{"action": "number.set_value",
                                              "target": {"entity_id": PRIVATE_VALUE},
                                              "data": {"value": expected}}])

    def test_private_non_unbind_modes_receive_updates(self):
        """Any private bind state other than unbind still receives the source temperature."""
        # Writing the private number is what makes the converter publish remote_bound.
        for mode in PRIVATE_MODES:
            with self.subTest(mode=mode):
                run = private_mqtt_source()
                run.set_state(PRIVATE_MODE, mode)
                run.fire("source_temperature")
                self.assertEqual(run.calls, [{"action": "number.set_value",
                                              "target": {"entity_id": PRIVATE_VALUE},
                                              "data": {"value": 20}}])
                self.assertNotIn("select.select_option", [call["action"] for call in run.calls])

    def test_private_unbind_modes_do_not_receive_updates(self):
        """Leave an unbound private converter under user control."""
        # A temperature write would otherwise force the converter back to remote_bound.
        for mode in ("unbound", "local_unbound", "unknown", "unavailable"):
            with self.subTest(mode=mode):
                run = private_mqtt_source()
                run.set_state(PRIVATE_MODE, mode)
                run.fire("source_temperature")
                self.assertEqual(run.calls, [])

    def test_official_entities_are_preferred_when_both_converters_are_present(self):
        """Keep writing the official number if both entity pairs exist on the device."""
        # A mixed registry must not send the same reading to two destination controls.
        run = single_source(RemoteTemperatureTests.cases[0], "mqtt")
        run.entity_map["target"].extend([PRIVATE_MODE, PRIVATE_VALUE])
        run.set_state(PRIVATE_MODE, "remote_bound")
        run.set_state(PRIVATE_VALUE, "20", "°C")
        run.fire("source_temperature")
        self.assertEqual(run.calls[0]["target"]["entity_id"], OFFICIAL_VALUE)

    def test_missing_or_ambiguous_private_controls_fail_closed(self):
        """Refuse incomplete or duplicate private matches rather than guessing."""
        # Official controls remain absent so the private fallback is the only path.
        for entity in (PRIVATE_MODE, PRIVATE_VALUE):
            for ambiguous in (False, True):
                run = private_mqtt_source()
                if ambiguous:
                    duplicate = entity + "_2"
                    snapshot = run.states[entity]
                    run.entity_map["target"].append(duplicate)
                    run.set_state(duplicate, snapshot["state"], **snapshot["attributes"])
                else:
                    run.entity_map["target"].remove(entity)
                run.fire("source_temperature")
                self.assertEqual(run.calls, [])

    def test_numbered_private_controls_still_receive_updates(self):
        """HA conflict suffixes must not hide the private converter pair."""
        # Numbering-only cases check suffix handling for the new MQTT contracts.
        def exercise(run, entity_ids):
            """Send one converted source update through the renamed private number."""
            # The write target must follow the numbered private entity ID.
            run.fire("source_temperature")

        assert_entity_id_compatibility(self, private_mqtt_source, exercise, "target",
                                       expected_actions=["number.set_value"],
                                       variants=NUMBERED_ENTITY_IDS)

    def test_wrong_model_id_and_foreign_private_entities_do_not_send(self):
        """Private controls on another device or a mismatched model ID cannot write."""
        # Discovery stays scoped to the selected thermostat.
        run = private_mqtt_source()
        run.devices["target"]["model_id"] = "OTHER"
        run.fire("source_temperature")
        self.assertEqual(run.calls, [])
        run = private_mqtt_source()
        run.entity_map["other"] = run.entity_map["target"]
        run.entity_map["target"] = []
        run.fire("source_temperature")
        self.assertEqual(run.calls, [])
