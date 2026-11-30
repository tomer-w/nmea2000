# pylint: disable=missing-module-docstring,missing-class-docstring,missing-function-docstring
"""Verify NMEA 2000 decoding across supported frame formats and field types."""

import json
import math
import os
import struct
import uuid
from datetime import datetime, timedelta

import can
import pytest

from nmea2000 import decoder_formats, pgns
from nmea2000.consts import FieldTypes, PhysicalQuantities
from nmea2000.decoder import InvalidFrameError, NMEA2000Decoder, NMEA2000Message
from nmea2000.encoder import create_encoder
from nmea2000.input_formats import N2KFormat
from nmea2000.message import IsoName, NMEA2000Field

DUMP_TO_FILE = None
# DUMP_TO_FILE = './dumps/pgn_dump.jsonl'


def _get_decoder(
    exclude_pgns=None,
    include_pgns=None,
    preferred_units=None,
    build_network_map=False,
    exclude_manufacturer_code=None,
    already_combined=False,
):
    return NMEA2000Decoder(
        exclude_pgns=exclude_pgns,
        include_pgns=include_pgns,
        exclude_manufacturer_code=exclude_manufacturer_code,
        preferred_units=preferred_units,
        dump_to_file=DUMP_TO_FILE,
        build_network_map=build_network_map,
        already_combined=already_combined,
    )


def _validate_65280_message(msg: NMEA2000Message | None):
    assert isinstance(msg, NMEA2000Message)
    assert msg.PGN == 65280
    assert msg.priority == 7
    assert msg.source == 9
    assert msg.destination == 255
    assert msg.description == "Furuno: Heave"
    assert len(msg.fields) == 5
    assert msg.fields[0].id == "manufacturerCode"
    assert msg.fields[0].name == "Manufacturer Code"
    assert msg.fields[0].description == "Furuno"
    assert msg.fields[0].value == "Furuno"
    assert msg.fields[0].type == FieldTypes.LOOKUP
    assert msg.fields[2].id == "industryCode"
    assert msg.fields[2].name == "Industry Code"
    assert msg.fields[2].description == "Marine Industry"
    assert msg.fields[2].value == "Marine Industry"
    assert msg.fields[3].value == -0.036000000000000004
    assert msg.fields[3].type == FieldTypes.NUMBER
    assert msg.fields[3].physical_quantities == PhysicalQuantities.DISTANCE
    assert not msg.fields[3].part_of_primary_key
    assert msg.get_field_str_value_by_id("industryCode") == "Marine Industry"


def test_single_parse():
    """Decodes the sample Furuno heave ASCII frame into PGN 65280 fields."""
    decoder = _get_decoder()
    msg = decoder.decode("A000057.055 09FF7 0FF00 3F9FDCFFFFFFFFFF")
    _validate_65280_message(msg)


def test_single_parse_with_json():
    """Writes configured dump output only for decoded PGN 65280 messages."""
    filename = f"./dumps/pgn_dump_{uuid.uuid4().hex[:8]}.jsonl"
    with NMEA2000Decoder(dump_to_file=filename, dump_pgns=[65280]) as decoder:
        msg = decoder.decode("A000057.055 09FF7 0FF00 3F9FDCFFFFFFFFFF")
    _validate_65280_message(msg)
    assert os.path.exists(filename)
    with open(filename, "r", encoding="utf-8") as f:
        lines = f.read().splitlines()
        assert len(lines) == 1
    os.remove(filename)


def test_yacht_devices_decode():
    """Decodes Yacht Devices text input into the expected pressure message fields."""
    decoder = _get_decoder()
    msg = decoder.decode("00:01:54.330 R 15FD0A10 00 00 00 68 65 0F 00 FF")
    assert isinstance(msg, NMEA2000Message)
    assert msg.PGN == 130314
    assert msg.id == "actualPressure"
    assert msg.priority == 5
    assert msg.source == 16
    assert msg.destination == 255
    assert msg.description == "Actual Pressure"
    assert msg.ttl == timedelta(milliseconds=2000)
    assert msg.fields[0].name == "SID"
    assert msg.fields[0].value == 0
    assert msg.fields[1].name == "Instance"
    assert msg.fields[1].value == 0
    assert msg.fields[2].name == "Source"
    assert msg.fields[2].value == "Atmospheric"
    assert msg.fields[3].name == "Pressure"
    assert msg.fields[3].value == 100900
    assert msg.fields[3].unit_of_measurement == "Pa"
    assert msg.fields[3].physical_quantities == PhysicalQuantities.PRESSURE
    assert msg.fields[4].name == "Reserved"
    assert msg.fields[4].value == 255


def test_yacht_devices_decode_uses_current_date(monkeypatch):
    """Uses the current date when a Yacht Devices timestamp omits the calendar date."""

    class FrozenDateTime(datetime):
        """Returns a deterministic current date for timestamp reconstruction."""

        @classmethod
        def now(cls, tz=None):
            current = cls(2026, 4, 9, 12, 0, 0)
            if tz is not None:
                return current.astimezone(tz)
            return current

    monkeypatch.setattr(decoder_formats, "datetime", FrozenDateTime)

    decoder = _get_decoder()
    msg = decoder.decode("01:20:16.311 R 09F11307 FF F3 3F 00 00 FF FF FF")

    assert isinstance(msg, NMEA2000Message)
    assert msg.timestamp == datetime(2026, 4, 9, 1, 20, 16, 311000)


def test_bitlookup_parse():
    """Decodes bit lookup fields and preferred temperature units in engine data."""
    decoder = _get_decoder(
        preferred_units={PhysicalQuantities.TEMPERATURE: "C"}, already_combined=True
    )
    msg = decoder.decode(
        "2016-04-09T16:41:39.628Z,2,127489,16,255,26,00,2f,06,ff,ff,e3,73,65,05,ff,7f,72,10,00,00,ff,ff,ff,ff,ff,06,00,00,00,7f,7f"
    )
    assert isinstance(msg, NMEA2000Message)
    assert msg.PGN == 127489
    assert msg.priority == 2
    assert msg.source == 16
    assert msg.destination == 255
    assert msg.description == "Engine Parameters, Dynamic"
    assert len(msg.fields) == 14
    assert msg.fields[0].name == "Instance"
    assert msg.fields[0].value == "Single Engine or Dual Engine Port"
    assert msg.fields[1].name == "Oil pressure"
    assert msg.fields[1].value == 158300
    assert msg.fields[1].unit_of_measurement == "Pa"
    assert msg.fields[1].physical_quantities == PhysicalQuantities.PRESSURE
    assert msg.fields[2].name == "Oil temperature"
    assert msg.fields[2].value is None
    assert msg.fields[2].unit_of_measurement == "C"
    assert msg.fields[2].physical_quantities == PhysicalQuantities.TEMPERATURE
    assert msg.fields[3].name == "Temperature"
    assert msg.fields[3].value == 23.52
    assert msg.fields[4].name == "Alternator Potential"
    assert msg.fields[4].value == 13.81
    assert msg.fields[5].name == "Fuel Rate"
    assert msg.fields[5].value is None
    assert msg.fields[6].name == "Total Engine hours"
    assert msg.fields[6].value == 4210
    assert msg.fields[7].name == "Coolant Pressure"
    assert msg.fields[7].value is None
    assert msg.fields[8].name == "Fuel Pressure"
    assert msg.fields[8].value is None
    assert msg.fields[10].name == "Discrete Status 1"
    assert msg.fields[10].value == "Over Temperature, Low Oil Pressure"
    assert msg.fields[11].name == "Discrete Status 2"
    assert msg.fields[11].value == ""
    assert msg.fields[12].name == "Engine Load"
    assert msg.fields[12].value is None
    assert msg.fields[13].name == "Engine Torque"
    assert msg.fields[13].value is None


def test_bitlookup_parse2():
    """Applies preferred pressure and temperature units to decoded engine fields."""
    decoder = _get_decoder(
        preferred_units={
            PhysicalQuantities.TEMPERATURE: "C",
            PhysicalQuantities.PRESSURE: "Bar",
        },
        already_combined=True,
    )
    msg = decoder.decode(
        "1970-01-01T16:41:39.628Z,2,127489,16,255,26,00,2f,06,10,20,e3,73,65,05,65,04,72,10,00,00,10,20,30,40,ff,06,00,ff,00,30,18"
    )
    assert isinstance(msg, NMEA2000Message)
    assert msg.PGN == 127489
    assert msg.priority == 2
    assert msg.source == 16
    assert msg.destination == 255
    assert msg.description == "Engine Parameters, Dynamic"
    assert len(msg.fields) == 14
    assert msg.fields[0].name == "Instance"
    assert msg.fields[0].value == "Single Engine or Dual Engine Port"
    assert msg.fields[1].name == "Oil pressure"
    assert msg.fields[1].value == 1.583
    assert msg.fields[1].unit_of_measurement == "Bar"
    assert msg.fields[1].physical_quantities == PhysicalQuantities.PRESSURE
    assert msg.fields[2].name == "Oil temperature"
    assert msg.fields[2].value == 547.65
    assert msg.fields[2].unit_of_measurement == "C"
    assert msg.fields[2].physical_quantities == PhysicalQuantities.TEMPERATURE
    assert msg.fields[3].name == "Temperature"
    assert msg.fields[3].value == 23.52
    assert msg.fields[4].name == "Alternator Potential"
    assert msg.fields[4].value == 13.81
    assert msg.fields[5].name == "Fuel Rate"
    assert msg.fields[5].value == 112.5
    assert msg.fields[6].name == "Total Engine hours"
    assert msg.fields[6].value == 4210
    assert msg.fields[7].name == "Coolant Pressure"
    assert msg.fields[7].value == 8.208
    assert msg.fields[7].unit_of_measurement == "Bar"
    assert msg.fields[8].name == "Fuel Pressure"
    assert msg.fields[8].value == 164.32
    assert msg.fields[8].unit_of_measurement == "Bar"
    assert msg.fields[10].name == "Discrete Status 1"
    assert msg.fields[10].value == "Over Temperature, Low Oil Pressure"
    assert msg.fields[11].name == "Discrete Status 2"
    assert (
        msg.fields[11].value
        == "Warning Level 1, Warning Level 2, Power Reduction, Maintenance Needed, Engine Comm Error, Sub or Secondary Throttle, Neutral Start Protect, Engine Shutting Down"
    )
    assert msg.fields[12].name == "Engine Load"
    assert msg.fields[12].value == 48
    assert msg.fields[12].unit_of_measurement == "%"
    assert msg.fields[13].name == "Engine Torque"
    assert msg.fields[13].value == 24
    assert msg.fields[13].unit_of_measurement == "%"


def test_indirect_lookup_parse():
    """Decodes ISO address claim fields that use indirect lookup tables."""
    decoder = _get_decoder(already_combined=True)
    msg = decoder.decode(
        "2022-09-10T12:10:16.614Z,6,60928,5,255,8,fb,9b,70,22,00,9b,50,c0"
    )
    assert isinstance(msg, NMEA2000Message)
    assert msg.PGN == 60928
    assert msg.priority == 6
    assert msg.source == 5
    assert msg.destination == 255
    assert msg.description == "ISO Address Claim"
    assert len(msg.fields) == 10
    assert msg.fields[0].name == "Unique Number"
    assert msg.fields[0].value == 1088507
    assert msg.fields[1].name == "Manufacturer Code"
    assert msg.fields[1].value == "Navico"
    assert msg.fields[2].name == "Device Instance Lower"
    assert msg.fields[2].value == 0
    assert msg.fields[3].name == "Device Instance Upper"
    assert msg.fields[3].value == 0
    assert msg.fields[4].name == "Device Function"
    assert msg.fields[4].value == "Rudder"
    assert msg.fields[6].name == "Device Class"
    assert msg.fields[6].value == "Steering and Control surfaces"
    assert msg.fields[7].name == "System Instance"
    assert msg.fields[7].value == 0
    assert msg.fields[8].name == "Industry Group"
    assert msg.fields[8].value == "Marine Industry"
    assert msg.fields[9].name == "Arbitrary address capable"
    assert msg.fields[9].value == "Yes"


def test_string_fix_parse():
    """Decodes fixed-length string fields from product information messages."""
    decoder = _get_decoder(already_combined=True)
    msg = decoder.decode(
        "2011-04-25-06:25:02.017,6,126996,60,255,134,ba,04,96,26,4d,61,73,74,65,72,42,75,73,20,4e,4d,45,41,20,49,6e,74,65,72,66,61,63,65,00,00,00,00,00,00,00,00,31,2e,30,30,00,00,00,00,00,00,00,00,00,00,00,00,00,00,00,00,00,00,00,00,00,00,00,00,00,00,00,00,31,2e,30,30,00,00,00,00,00,00,00,00,00,00,00,00,00,00,00,00,00,00,00,00,00,00,00,00,00,00,00,00,58,44,31,38,41,30,30,31,39,00,00,00,00,00,00,00,00,4e,4d,45,41,32,30,30,30,00,00,00,00,00,00,00,03,00"
    )
    assert isinstance(msg, NMEA2000Message)
    assert msg.PGN == 126996
    assert msg.priority == 6
    assert msg.source == 60
    assert msg.destination == 255
    assert msg.description == "Product Information"
    assert len(msg.fields) == 8
    assert msg.fields[0].name == "NMEA 2000 Version"
    assert msg.fields[0].value == 1.21
    assert msg.fields[1].name == "Product Code"
    assert msg.fields[1].value == 9878
    assert msg.fields[2].name == "Model ID"
    assert msg.fields[2].value == "MasterBus NMEA Interface"
    assert msg.fields[3].name == "Software Version Code"
    assert msg.fields[3].value == "1.00"
    assert msg.fields[4].name == "Model Version"
    assert msg.fields[4].value == "1.00"
    assert msg.fields[5].name == "Model Serial Code"
    assert msg.fields[5].value == "XD18A0019"
    assert msg.fields[6].name == "Certification Level"
    assert msg.fields[6].raw_value == 3
    assert msg.fields[7].name == "Load Equivalency"
    assert msg.fields[7].value == 0


def test_string_lz_parse():
    """Decodes length-prefixed zero-terminated strings in Fusion tuner messages."""
    decoder = _get_decoder(already_combined=True)
    msg = decoder.decode(
        "2020-08-22T13:52:52.054Z,7,130820,49,255,20,a3,99,0b,80,01,02,00,c6,3e,05,c7,08,41,56,52,4f,54,52,4f,53"
    )
    assert isinstance(msg, NMEA2000Message)
    assert msg.PGN == 130820
    assert msg.priority == 7
    assert msg.source == 49
    assert msg.destination == 255
    assert msg.description == "Fusion: Tuner"
    assert len(msg.fields) == 9
    assert msg.fields[0].name == "Manufacturer Code"
    assert msg.fields[0].value == "Fusion Electronics"
    assert msg.fields[3].name == "Message ID"
    assert msg.fields[3].value == "Tuner"
    assert msg.fields[4].name == "Source ID"
    assert msg.fields[4].value == "FM"
    assert msg.fields[6].name == "Frequency"
    assert msg.fields[6].value == 88000000
    assert msg.fields[6].unit_of_measurement == "Hz"
    assert msg.fields[6].physical_quantities == PhysicalQuantities.FREQUENCY
    assert msg.fields[8].name == "Track"
    assert msg.fields[8].value == "AVROTROS"


def test_string_lau_parse():
    """Decodes LAU string fields, including Unicode text, from configuration data."""
    decoder = _get_decoder(already_combined=True)
    msg = decoder.decode(
        "2021-01-30-20:43:21.684,6,126998,1,255,19,07,01,68,65,6C,6C,6F,0c,00,77,00,F3,00,72,00,6C,00,64,00"
    )
    assert isinstance(msg, NMEA2000Message)
    assert msg.PGN == 126998
    assert msg.priority == 6
    assert msg.source == 1
    assert msg.destination == 255
    assert msg.description == "Configuration Information"
    assert len(msg.fields) == 3
    assert msg.fields[0].name == "Installation Description #1"
    assert msg.fields[0].value == "hello"
    assert msg.fields[1].name == "Installation Description #2"
    assert msg.fields[1].value == "wórld"
    assert msg.fields[2].name == "Manufacturer Information"
    assert msg.fields[2].value is None


def test_json():
    """Serializes and deserializes decoded messages without losing field data."""
    decoder = _get_decoder()
    msg = decoder.decode("A000057.055 09FF7 0FF00 3F9FDCFFFFFFFFFF")
    assert isinstance(msg, NMEA2000Message)
    json_msg = msg.to_json()
    data = json.loads(json_msg)
    assert data["PGN"] == msg.PGN
    assert data["priority"] == msg.priority
    assert data["source"] == msg.source
    assert data["destination"] == msg.destination
    assert data["description"] == msg.description
    assert len(data["fields"]) == len(msg.fields)
    for field in msg.fields:
        field_data = data["fields"].pop(0)
        assert field_data["id"] == field.id
        assert field_data["name"] == field.name
        assert field_data["description"] == field.description
        assert field_data["unit_of_measurement"] == field.unit_of_measurement
        assert field_data["value"] == field.value
        assert field_data["raw_value"] == field.raw_value
    msg2 = NMEA2000Message.from_json(json_msg)
    assert msg2.PGN == msg.PGN
    assert msg2.priority == msg.priority
    assert msg2.source == msg.source
    assert msg2.destination == msg.destination
    assert msg2.description == msg.description
    assert isinstance(msg2.timestamp, datetime)
    assert msg2.timestamp == msg.timestamp
    assert len(msg2.fields) == len(msg.fields)
    for field in msg.fields:
        field2 = msg2.fields.pop(0)
        assert field2.id == field.id
        assert field2.name == field.name
        assert field2.description == field.description
        assert field2.unit_of_measurement == field.unit_of_measurement
        assert field2.value == field.value
        assert field2.raw_value == field.raw_value


def _validate_130842_message(msg: NMEA2000Message | None):
    assert isinstance(msg, NMEA2000Message)
    assert msg.PGN == 130842
    assert msg.priority == 7
    assert msg.source == 9
    assert msg.destination == 255
    assert msg.description == "Furuno: Six Degrees Of Freedom Movement"
    assert len(msg.fields) == 11
    assert msg.fields[3].id == "a"
    assert msg.fields[3].value == 36
    assert msg.fields[4].id == "b"
    assert msg.fields[4].value == -1
    assert msg.fields[5].id == "c"
    assert msg.fields[5].value == -17
    assert msg.fields[6].id == "d"
    assert msg.fields[6].value == 0
    assert msg.fields[7].id == "rollRate"
    assert msg.fields[7].value == pytest.approx(-0.0017802358370342163)
    assert msg.fields[7].unit_of_measurement == "rad/s"
    assert not msg.fields[7].part_of_primary_key
    assert msg.fields[8].id == "pitchRate"
    assert msg.fields[8].value == pytest.approx(-0.0014486232791552935)
    assert msg.fields[8].unit_of_measurement == "rad/s"
    assert msg.fields[9].id == "yawRate"
    assert msg.fields[9].value == pytest.approx(8.726646259971648e-05)
    assert msg.fields[9].unit_of_measurement == "rad/s"
    assert msg.fields[10].id == "i"
    assert msg.fields[10].value == 0


def test_iso_address_parse():
    """Reuses an address-claim ISO name when later messages share the same source."""
    decoder = _get_decoder(build_network_map=True, already_combined=True)
    msg_60928 = decoder.decode(
        "2022-09-10T12:10:16.614Z,6,60928,5,255,8,fb,9b,70,22,00,9b,50,c0"
    )
    assert isinstance(msg_60928, NMEA2000Message)
    assert msg_60928.source_iso_name is not None
    msg_126998 = decoder.decode(
        "2021-01-30-20:43:21.684,6,126998,5,255,19,07,01,68,65,6C,6C,6F,0c,00,77,00,F3,00,72,00,6C,00,64,00"
    )
    assert isinstance(msg_126998, NMEA2000Message)
    assert msg_126998.PGN == 126998
    assert msg_126998.source_iso_name is not None
    assert msg_126998.source_iso_name == msg_60928.source_iso_name
    # hash with ISO name is commented out for now
    # assert msg_126998.hash == "027d58d31145159c43becc14347a9c7d"
    assert msg_126998.hash == "4dbb7cdd4fdd29c2e269665a1faaff00"
    msg_126998_2 = decoder.decode(
        "2021-01-30-20:43:21.684,6,126998,4,255,19,07,01,68,65,6C,6C,6F,0c,00,77,00,F3,00,72,00,6C,00,64,00"
    )
    assert msg_126998_2 is None


def test_iso_address_parse_zero():
    """Decodes an ISO address claim whose packed name includes zero-valued fields."""
    decoder = _get_decoder(already_combined=True)
    msg_60928 = decoder.decode(
        "2000-09-10T12:10:16.614Z,6,60928,5,255,8,f5,01,c0,2c,ef,aa,46,c0"
    )
    assert isinstance(msg_60928, NMEA2000Message)
    assert msg_60928.source_iso_name is not None


def test_iso_name_pack_name_from_message():
    """Packs the source ISO name from a decoded address-claim message."""
    decoder = _get_decoder(already_combined=True)
    msg_60928 = decoder.decode(
        "2022-09-10T12:10:16.614Z,6,60928,5,255,8,fb,9b,70,22,00,9b,50,c0"
    )
    assert isinstance(msg_60928, NMEA2000Message)
    assert msg_60928.source_iso_name is not None
    assert IsoName.pack_name_from_message(msg_60928) == msg_60928.source_iso_name.name


def test_iso_address_parse_exclude():
    """Falls back to the encoded source ISO name when address-claim PGNs are excluded."""
    decoder = _get_decoder(exclude_pgns=[60928], already_combined=True)
    msg_60928 = decoder.decode(
        "2022-09-10T12:10:16.614Z,6,60928,5,255,8,fb,9b,70,22,00,9b,50,c0"
    )
    assert msg_60928 is None
    msg_126998 = decoder.decode(
        "2021-01-30-20:43:21.684,6,126998,5,255,19,07,01,68,65,6C,6C,6F,0c,00,77,00,F3,00,72,00,6C,00,64,00"
    )
    assert isinstance(msg_126998, NMEA2000Message)
    assert msg_126998.PGN == 126998
    assert isinstance(msg_126998.source_iso_name, IsoName)
    assert msg_126998.source_iso_name.name == 13857746478299126779


def test_iso_address_parse_exclude_2():
    """Supports excluding address claims by PGN id string as well as by number."""
    decoder = _get_decoder(exclude_pgns=["isoAddressClaim"], already_combined=True)
    msg_60928 = decoder.decode(
        "2022-09-10T12:10:16.614Z,6,60928,5,255,8,fb,9b,70,22,00,9b,50,c0"
    )
    assert msg_60928 is None
    msg_126998 = decoder.decode(
        "2021-01-30-20:43:21.684,6,126998,5,255,19,07,01,68,65,6C,6C,6F,0c,00,77,00,F3,00,72,00,6C,00,64,00"
    )
    assert isinstance(msg_126998, NMEA2000Message)
    assert msg_126998.PGN == 126998
    assert isinstance(msg_126998.source_iso_name, IsoName)
    assert msg_126998.source_iso_name.name == 13857746478299126779


def test_exclude_manufacturer_code():
    """Drops messages whose decoded manufacturer code is configured as excluded."""
    decoder = _get_decoder(
        exclude_pgns=[60928],
        exclude_manufacturer_code=["Navico"],
        build_network_map=True,
        already_combined=True,
    )
    msg_60928 = decoder.decode(
        "2022-09-10T12:10:16.614Z,6,60928,5,255,8,fb,9b,70,22,00,9b,50,c0"
    )
    assert msg_60928 is None
    msg_126998 = decoder.decode(
        "2021-01-30-20:43:21.684,6,126998,5,255,19,07,01,68,65,6C,6C,6F,0c,00,77,00,F3,00,72,00,6C,00,64,00"
    )
    assert msg_126998 is None


def test_fast_parse():
    """Decodes the sample fast-packet Furuno motion message into PGN 130842."""
    decoder = _get_decoder()
    msg = decoder.decode(
        "A000057.063 09FF7 1FF1A 3F9F24000000FFFFFFFFEFFFFFFF009AFFFFFFADFFFFFF050000000000"
    )
    _validate_130842_message(msg)


def test_encode():
    """Re-encodes a decoded single-frame message back to its ASCII payload form."""
    decoder = _get_decoder()
    encoder = create_encoder()
    msg = decoder.decode("A000057.055 09FF7 0FF00 3F9FDCFFFFFFFFFF")
    assert isinstance(msg, NMEA2000Message)
    nmea_str = encoder.encode(msg)
    assert nmea_str == "09FF7 0FF00 3F9FDCFFFFFFFFFF"


def test_exclude():
    """Returns no message when the decoded PGN is explicitly excluded."""
    decoder = _get_decoder(exclude_pgns=[65280])
    msg = decoder.decode("A000057.055 09FF7 0FF00 3F9FDCFFFFFFFFFF")
    assert msg is None


def test_include():
    """Decodes a message when its PGN is explicitly included."""
    decoder = _get_decoder(include_pgns=[65280])
    msg = decoder.decode("A000057.055 09FF7 0FF00 3F9FDCFFFFFFFFFF")
    _validate_65280_message(msg)


def test_include_by_number_and_by_id():
    """A PGN included by number is kept when the include list also names ids."""
    decoder = _get_decoder(include_pgns=[65280, "vesselHeading"])
    msg = decoder.decode("A000057.055 09FF7 0FF00 3F9FDCFFFFFFFFFF")
    _validate_65280_message(msg)


def test_include_with_network_map():
    """Keeps included PGNs decodable even when excluded claims are omitted from the network map."""
    decoder = _get_decoder(
        include_pgns=[126998], build_network_map=True, already_combined=True
    )
    msg_60928 = decoder.decode(
        "2022-09-10T12:10:16.614Z,6,60928,5,255,8,fb,9b,70,22,00,9b,50,c0"
    )
    assert msg_60928 is None
    msg_126998 = decoder.decode(
        "2021-01-30-20:43:21.684,6,126998,5,255,19,07,01,68,65,6C,6C,6F,0c,00,77,00,F3,00,72,00,6C,00,64,00"
    )
    assert isinstance(msg_126998, NMEA2000Message)


def test_tcp_bytes():
    """Decodes a TCP-format byte frame into the same PGN 65280 message."""
    decoder = _get_decoder()
    msg = decoder.decode(bytes.fromhex("881cff00093f9fdcffffffffff"))
    _validate_65280_message(msg)


def test_usb_bytes():
    """Decodes a WaveShare USB-format byte frame into PGN 65280."""
    decoder = _get_decoder()
    msg = decoder.decode(bytes.fromhex("aa550102010900ff1c083f9fdcffffffffff00e5"))
    _validate_65280_message(msg)


def test_usb_bytes_invalid_checksum():
    """Rejects USB-format frames whose checksum does not match the payload."""
    decoder = _get_decoder()
    with pytest.raises(InvalidFrameError, match="Invalid checksum"):
        decoder.decode(bytes.fromhex("aa550102010900ff1c083f9fdcffffffffff00ff"))


def test_usb_bytes_invalid_header():
    """Rejects USB-format frames with an unexpected header prefix."""
    decoder = _get_decoder()
    with pytest.raises(InvalidFrameError, match="prefix"):
        decoder.decode(bytes.fromhex("bb550102010900ff1c083f9fdcffffffffff00e5"))


def test_usb_bytes_invalid_length():
    """Rejects truncated USB-format frames before attempting to decode them."""
    decoder = _get_decoder()
    with pytest.raises(InvalidFrameError, match="not 20 bytes"):
        decoder.decode(bytes.fromhex("aa550102010900ff1c08"))


def test_iso_request_decode():
    """Preserves ISO Request field values through binary and JSON round-trips."""
    decoder = _get_decoder()
    msg = decoder.decode("2012-06-17-15:02:11.000,6,59904,0,255,3,14,f0,01")
    assert isinstance(msg, NMEA2000Message)
    encoder = create_encoder(N2KFormat.WAVESHARE)
    msg_bytes = encoder.encode(msg)[0]
    assert isinstance(msg_bytes, bytes)
    msg2 = _get_decoder().decode(msg_bytes)
    assert isinstance(msg2, NMEA2000Message)
    assert msg2.PGN == 59904
    assert msg2.fields[0].raw_value == msg.fields[0].raw_value
    str_json = msg.to_json()
    msg3 = NMEA2000Message.from_json(str_json)
    assert isinstance(msg3, NMEA2000Message)
    assert msg3.PGN == 59904
    assert msg3.fields[0].raw_value == msg.fields[0].raw_value


@pytest.mark.parametrize("source", [254, 90])
@pytest.mark.parametrize("minutes_since_start", [0, 9])
@pytest.mark.parametrize(
    ("pgn", "payload"),
    [
        (59904, "14,f0,01"),  # Product Information
        (59904, "16,f0,01"),  # Configuration Information
        (59904, "00,00,00"),
        (59904, "ff,ff,ff"),
        (59904, ""),
        (59904, "00,ee"),
        (59904, "00,ee,00,ff"),
        (59904, "00,ee,00,ff,ff,ff,ff,ff"),
        (127250, "00,00,00,00,00,00,00,00"),
    ],
)
def test_network_map_does_not_bypass_other_unknown_source_messages(
    source, minutes_since_start, pgn, payload
):
    decoder = decoder_formats.PythonCanDecoder(
        build_network_map=True,
        started_at=datetime.now() - timedelta(minutes=minutes_since_start),
    )
    wire_pgn = pgn | 255 if pgn == 59904 else pgn
    frame = can.Message(
        arbitration_id=(6 << 26) | (wire_pgn << 8) | source,
        data=bytes.fromhex(payload.replace(",", "")),
        is_extended_id=True,
    )
    assert decoder.decode(frame) is None


@pytest.mark.parametrize(
    ("options", "included"),
    [
        ({}, True),
        ({"include_pgns": [59904]}, True),
        ({"include_pgns": ["isoRequest"]}, True),
        ({"exclude_pgns": [59904]}, False),
        ({"exclude_pgns": ["isoRequest"]}, False),
        ({"include_pgns": [127250]}, False),
        ({"include_pgns": [127250, "vesselHeading"]}, False),
    ],
)
def test_address_claim_request_preserves_pgn_filters(options, included):
    decoder = _get_decoder(build_network_map=True, **options)
    message = decoder.decode(
        "2026-11-30T00:00:00.000Z,6,59904,254,255,3,00,ee,00"
    )
    assert (message is not None) == included


@pytest.mark.parametrize("minutes_since_start", [0, 9, 11])
@pytest.mark.parametrize("requested_pgn", [60928, 126996])
def test_network_map_request_startup_window(minutes_since_start, requested_pgn):
    decoder = decoder_formats.PythonCanDecoder(
        build_network_map=True,
        started_at=datetime.now() - timedelta(minutes=minutes_since_start),
    )
    message = decoder.decode(
        can.Message(
            arbitration_id=(6 << 26) | (0xEAFF << 8) | 254,
            data=requested_pgn.to_bytes(3, "little"),
            is_extended_id=True,
        )
    )
    assert (message is not None) == (requested_pgn == 60928 or minutes_since_start >= 10)


def test_decode_yacht_devices_receive():
    """Decodes a Yacht Devices transmit-status frame into a message object."""
    decoder = _get_decoder()
    msg = decoder.decode("21:31:42.671 T 01F010B3 FF FF 0C 4F 70 BE 3E 33")
    assert isinstance(msg, NMEA2000Message)


def test_decode_yacht_devices_receive_2():
    """Decodes a second Yacht Devices transmit-status frame into a message object."""
    decoder = _get_decoder()
    msg = decoder.decode("21:31:42.520 T 01F119B3 57 00 00 8D 0B FA FE FF")
    assert isinstance(msg, NMEA2000Message)


def test_decode_speed():
    """Converts decoded wind speed into the configured preferred speed units."""
    decoder = _get_decoder(preferred_units={PhysicalQuantities.SPEED: "kts"})
    msg = decoder.decode("A000057.067 22FF2 1FD02 075101744CFAFFFF")
    assert isinstance(msg, NMEA2000Message)
    assert msg.PGN == 130306
    assert msg.priority == 2
    assert msg.source == 34
    assert msg.destination == 255
    assert msg.description == "Wind Data"
    assert len(msg.fields) == 5
    assert msg.fields[1].name == "Wind Speed"
    assert msg.fields[1].unit_of_measurement == "kts"
    assert msg.fields[1].raw_value == 3.37  # m/s
    assert msg.fields[1].value == 6.6


def test_fusion():
    """Decodes the captured Fusion proprietary message as PGN 126720."""
    decoder = _get_decoder(already_combined=True)
    msg = decoder.decode(
        "2025-06-20T19:33:12.240Z,7,126720,0,255,11,a3,99,09,00,0b,07,00,00,00,02,02"
    )
    assert isinstance(msg, NMEA2000Message)
    assert msg.PGN == 126720


def test_python_can_decode():
    """Test decoding a python-can Message object."""
    decoder = _get_decoder()
    # Build a CAN message for PGN 65280 (Furuno: Heave)
    # Using the same data as test_single_parse but via python-can Message
    encoder = create_encoder(N2KFormat.PYTHON_CAN)
    original_msg = decoder.decode("A000057.055 09FF7 0FF00 3F9FDCFFFFFFFFFF")
    assert isinstance(original_msg, NMEA2000Message)

    # Encode to python-can messages
    can_messages = encoder.encode(original_msg)
    assert len(can_messages) == 1
    can_msg = can_messages[0]

    # Now decode the python-can message back
    decoder2 = _get_decoder()
    decoded = decoder2.decode(can_msg)
    _validate_65280_message(decoded)


# ===== Tests for newly supported field types =====
# Sample data sourced from https://github.com/canboat/canboat


def test_field_index_and_variable_decode():
    """Test decoding FIELD_INDEX and VARIABLE field types via PGN 126208 Request group function."""
    decoder = _get_decoder(already_combined=True)
    # From canboat samples/126208.raw — Request group function (func code = 0)
    # Expected: PGN=127501, parameter=0 (FIELD_INDEX), value=None (VARIABLE, no remaining bits)
    msg = decoder.decode(
        "2016-02-28T19:57:41.000Z,3,126208,40,72,08,00,0d,f2,01,f8,01,03,01"
    )
    assert isinstance(msg, NMEA2000Message)
    assert msg.PGN == 126208
    assert msg.description == "NMEA - Request group function"

    param_field = msg.get_field_by_id("parameter")
    assert param_field is not None
    assert param_field.type == FieldTypes.FIELD_INDEX

    value_field = msg.get_field_by_id("value")
    assert value_field is not None
    assert value_field.type == FieldTypes.VARIABLE


def test_field_index_command_group_function():
    """Test FIELD_INDEX in Command group function (func code = 1) with VARIABLE data."""
    decoder = _get_decoder(already_combined=True)
    # From canboat samples/126208.raw — Command group function
    msg = decoder.decode(
        "2020-04-19T00:35:55.571Z,2,126208,0,67,21,01,16,f0,01,ff,01,02,0e,01,"
        "59,44,3a,56,4f,4c,55,4d,45,20,36,30"
    )
    assert isinstance(msg, NMEA2000Message)
    assert msg.PGN == 126208
    assert msg.description == "NMEA - Command group function"

    param_field = msg.get_list_field_by_id(0, "parameter")
    assert param_field is not None
    assert param_field.type == FieldTypes.FIELD_INDEX
    assert isinstance(param_field.raw_value, (int, float))

    value_field = msg.get_list_field_by_id(0, "value")
    assert value_field is not None
    assert value_field.type == FieldTypes.VARIABLE
    assert value_field.value is not None  # has remaining data


def test_field_index_read_fields_group_function():
    """Test FIELD_INDEX in Read Fields group function (func code = 3)."""
    decoder = _get_decoder(already_combined=True)
    # From canboat analyzer/tests/pgn-test.in
    msg = decoder.decode(
        "2021-07-29T10:18:31.758Z,6,126208,36,0,11,03,02,fd,01,00,01,02,04,02,02,03"
    )
    assert isinstance(msg, NMEA2000Message)
    assert msg.PGN == 126208
    assert msg.description == "NMEA - Read Fields group function"

    # Repeating set 1 contains selectionParameter (FIELD_INDEX) + selectionValue (VARIABLE)
    assert msg.get_list_field_size() >= 1
    assert (
        msg.get_list_field_by_id(0, "selectionParameter").type == FieldTypes.FIELD_INDEX
    )
    assert msg.get_list_field_by_id(0, "selectionValue").type == FieldTypes.VARIABLE


def test_iso_name_decode():
    """Test decoding ISO_NAME field type via PGN 126983 (Alert)."""
    decoder = _get_decoder(already_combined=True)
    # From canboat analyzer/tests/pgn-126983.in — real Alert message with two ISO_NAME fields
    msg = decoder.decode(
        "2024-02-17T03:46:04.576Z,3,126983,0,1,28,"
        "01,02,03,00,f8,19,E8,E4,10,00,82,78,C0,04,01,3b,"
        "07,03,04,04,30,ef,34,12,21,67,32,32"
    )
    assert isinstance(msg, NMEA2000Message)
    assert msg.PGN == 126983
    assert msg.description == "Alert"

    # Check ISO_NAME fields — values verified against canboat expected output
    iso_fields = [f for f in msg.fields if f.type == FieldTypes.ISO_NAME]
    assert len(iso_fields) == 2

    src_name_field = msg.get_field_by_id("dataSourceNetworkIdName")
    assert src_name_field is not None
    assert src_name_field.type == FieldTypes.ISO_NAME
    assert src_name_field.raw_value == 13868977989282490393

    ack_name_field = msg.get_field_by_id("acknowledgeSourceNetworkIdName")
    assert ack_name_field is not None
    assert ack_name_field.type == FieldTypes.ISO_NAME
    assert ack_name_field.raw_value == 2383025354739811331

    # Also verify surrounding fields decoded correctly
    assert msg.get_field_by_id("alertType").value == "Emergency Alarm"
    assert msg.get_field_by_id("alertCategory").value == "Navigational"
    assert msg.get_field_by_id("alertId").raw_value == 63488


# Sample data from canboat/canboat samples/pgn127504.raw
PGN_127503_SAMPLE = "2021-07-29-09:00:42.386,6,127503,1,255,20,00,01,f0,00,05,2c,01,88,13,e8,03,80,15,00,00,80,15,00,00,64"
PGN_127503_UNAVAILABLE = "2021-07-29-09:00:43.386,6,127503,1,255,20,00,01,f5,00,ff,ff,ff,ff,ff,ff,ff,ff,ff,ff,ff,ff,ff,ff,ff,7f"
PGN_127504_SAMPLE = "2021-07-29-09:00:45.386,6,127504,1,255,20,00,01,e1,00,05,2c,01,88,13,e8,03,80,15,00,00,80,15,00,00,64"


def test_pgn_127503_repeating_fields_are_nmea2000field():
    """Test that PGN 127503 repeating field entries contain NMEA2000Field objects with full metadata."""
    decoder = _get_decoder(already_combined=True)
    msg = decoder.decode(PGN_127503_SAMPLE)
    assert msg is not None

    assert msg.PGN == 127503
    assert len(msg.fields) == 3
    assert msg.get_field_by_id("instance").value == 0
    assert msg.get_field_by_id("numberOfLines").value == 1

    assert msg.get_list_field_size() == 1

    # Validate field metadata
    assert msg.get_list_field_by_id(0, "voltage").value == 12.8
    assert msg.get_list_field_by_id(0, "voltage").unit_of_measurement == "V"
    assert msg.get_list_field_by_id(0, "voltage").type == FieldTypes.NUMBER
    assert (
        msg.get_list_field_by_id(0, "voltage").physical_quantities
        == PhysicalQuantities.POTENTIAL_DIFFERENCE
    )

    assert msg.get_list_field_by_id(0, "current").value == 30.0
    assert msg.get_list_field_by_id(0, "current").unit_of_measurement == "A"

    assert msg.get_list_field_by_id(0, "frequency").value == 50.0
    assert msg.get_list_field_by_id(0, "frequency").unit_of_measurement == "Hz"

    assert msg.get_list_field_by_id(0, "breakerSize").value == 100.0
    assert msg.get_list_field_by_id(0, "realPower").value == 5504
    assert msg.get_list_field_by_id(0, "reactivePower").value == 5504
    assert msg.get_list_field_by_id(0, "powerFactor").value == 1.0

    assert msg.get_list_field_by_id(0, "line").type == FieldTypes.LOOKUP
    assert msg.get_list_field_by_id(0, "line").value == "Line 1"

    assert msg.get_list_field_by_id(0, "reserved_20").type == FieldTypes.RESERVED


def test_pgn_127503_unavailable_fields():
    """Test that PGN 127503 with unavailable field values decodes None correctly."""
    decoder = _get_decoder(already_combined=True)
    msg = decoder.decode(PGN_127503_UNAVAILABLE)
    assert msg is not None

    # These fields have 0xFFFF raw values — should decode as None
    assert msg.get_list_field_by_id(0, "current").value is None
    assert msg.get_list_field_by_id(0, "frequency").value is None
    assert msg.get_list_field_by_id(0, "breakerSize").value is None
    assert msg.get_list_field_by_id(0, "realPower").value is None
    assert msg.get_list_field_by_id(0, "reactivePower").value is None

    # But line/acceptability should still have values
    assert msg.get_list_field_by_id(0, "line").value == "Line 2"
    assert msg.get_list_field_by_id(0, "acceptability").value == "Bad frequency"


def test_pgn_127504_repeating_fields_are_nmea2000field():
    """Test that PGN 127504 (AC Output Status) repeating fields are also NMEA2000Field."""
    decoder = _get_decoder(already_combined=True)
    msg = decoder.decode(PGN_127504_SAMPLE)
    assert msg is not None

    assert msg.PGN == 127504
    assert msg.get_list_field_size() == 1

    assert msg.get_list_field_by_id(0, "voltage").value == 12.8
    assert msg.get_list_field_by_id(0, "voltage").unit_of_measurement == "V"
    assert msg.get_list_field_by_id(0, "frequency").value == 50.0
    assert msg.get_list_field_by_id(0, "frequency").unit_of_measurement == "Hz"
    assert msg.get_list_field_by_id(0, "waveform").type == FieldTypes.LOOKUP
    assert msg.get_list_field_by_id(0, "waveform").value == "Sine wave"


def test_pgn_127503_multiple_lines():
    """Test that PGN 127503 with multiple AC lines creates multiple list entries."""
    # Construct a 2-line payload: instance=0, numberOfLines=2, then two repeating sets
    line1 = bytes(
        [
            0x00,  # line=0 (2b), acceptability=0 (2b), reserved=0 (4b)
            0x05,
            0x00,  # voltage=5 -> 0.05V
            0x2C,
            0x01,  # current=300 -> 30.0A
            0x88,
            0x13,  # frequency=5000 -> 50.0Hz
            0xE8,
            0x03,  # breakerSize=1000 -> 100.0A
            0x00,
            0x00,
            0x00,
            0x00,  # realPower=0
            0x00,
            0x00,
            0x00,
            0x00,  # reactivePower=0
            0x64,  # powerFactor=100 -> 1.0
        ]
    )
    line2 = bytes(
        [
            0x01,  # line=1 (2b), acceptability=0 (2b), reserved=0 (4b)
            0x0A,
            0x00,  # voltage=10 -> 0.10V
            0x58,
            0x02,  # current=600 -> 60.0A
            0x10,
            0x27,  # frequency=10000 -> 100.0Hz
            0xD0,
            0x07,  # breakerSize=2000 -> 200.0A
            0x00,
            0x00,
            0x00,
            0x00,  # realPower=0
            0x00,
            0x00,
            0x00,
            0x00,  # reactivePower=0
            0x32,  # powerFactor=50 -> 0.5
        ]
    )
    header = bytes([0x00, 0x02])  # instance=0, numberOfLines=2
    payload = header + line1 + line2
    data_raw = int.from_bytes(payload, byteorder="little")
    data_length_bits = len(payload) * 8

    msg = pgns.decode_pgn_127503(data_raw, data_length_bits)

    assert msg.get_list_field_size() == 2

    assert msg.get_list_field_by_id(0, "voltage").value == pytest.approx(0.05)
    assert msg.get_list_field_by_id(0, "current").value == 30.0
    assert msg.get_list_field_by_id(0, "frequency").value == 50.0
    assert msg.get_list_field_by_id(0, "powerFactor").value == 1.0

    assert msg.get_list_field_by_id(1, "voltage").value == pytest.approx(0.10)
    assert msg.get_list_field_by_id(1, "current").value == 60.0
    assert msg.get_list_field_by_id(1, "frequency").value == 100.0
    assert msg.get_list_field_by_id(1, "powerFactor").value == 0.5


def test_dynamic_field_decode():
    """Test decoding DYNAMIC_FIELD_KEY, DYNAMIC_FIELD_LENGTH, and DYNAMIC_FIELD_VALUE via PGN 130824."""
    decoder = _get_decoder(already_combined=True)
    # From canboat samples/ws320.raw — B&G key-value data (fast packet, 8 bytes)
    # Manufacturer: B&G (381), Industry: Marine (4), Key: Remote 9 (248), Length: 4
    msg = decoder.decode(
        "2018-02-14T15:55:07.944Z,3,130824,3,255,8,7d,99,f8,40,5a,58,80,05"
    )
    assert isinstance(msg, NMEA2000Message)
    assert msg.PGN == 130824
    assert msg.description == "B&G: key-value data"

    assert msg.get_list_field_size() >= 1

    key_field = msg.get_list_field_by_id(0, "key")
    assert key_field.type == FieldTypes.DYNAMIC_FIELD_KEY
    assert key_field.value == "Remote 9"
    assert key_field.raw_value == 248
    assert key_field.part_of_primary_key is True

    length_field = msg.get_list_field_by_id(0, "length")
    assert length_field.type == FieldTypes.DYNAMIC_FIELD_LENGTH
    assert length_field.raw_value == 4

    value_field = msg.get_list_field_by_id(0, "value")
    assert value_field.type == FieldTypes.DYNAMIC_FIELD_VALUE
    assert value_field.value is not None


def test_dynamic_field_length_overhead_decode_and_encode():
    """Use Navico record lengths excluding their three-byte record headers."""
    decoder = _get_decoder(already_combined=True)
    msg = decoder.decode(
        "2026-07-02-10:43:45.052,3,130823,19,255,43,"
        "13,99,ff,00,05,01,00,0a,00,55,02,bc,2f,00,96,50,c0,ff,"
        "04,02,26,00,00,04,02,27,00,00,04,02,7d,00,00,"
        "04,02,a5,00,00,04,02,99,01,00"
    )

    assert isinstance(msg, NMEA2000Message)
    assert msg.description == "Navico: Data Type Source Directory"
    assert msg.get_list_field_size() == 6
    assert msg.get_list_field_by_id(0, "length").value == 10
    assert msg.get_list_field_by_id(0, "dataType").value == (
        "Yanmar Fuel Level Tank1 Stbd"
    )
    first_value = msg.get_list_field_by_id(0, "value").value
    assert isinstance(first_value, bytes)
    assert len(first_value) == 7
    assert msg.get_list_field_by_id(1, "length").value == 4
    assert msg.get_list_field_by_id(1, "dataType").value == "Current Set"
    assert msg.get_list_field_by_id(1, "value").value == b"\x00"

    encoded = pgns.encode_pgn_130823_navicoDataTypeSourceDirectory(msg)
    assert encoded == bytes.fromhex(
        "13 99 ff 00 05 01 00 0a 00 55 02 bc 2f 00 96 50 c0 ff "
        "04 02 26 00 00 04 02 27 00 00 04 02 7d 00 00 "
        "04 02 a5 00 00 04 02 99 01 00"
    )


def test_decimal_decode():
    """Test decoding DECIMAL field type via PGN 129808 (DSC Distress Call Information)."""
    decoder = _get_decoder(already_combined=True)
    # From canboat samples/pgn129808.raw — real DSC message with BCD-encoded DECIMAL fields
    msg = decoder.decode(
        "2022-04-17-04:35:34.254,4,129808,3,255,83,"
        "70,70,33,14,00,5f,1e,6e,64,ff,ff,ff,ff,ff,ff,ff,ff,ff,ff,ff,ff,"
        "12,01,ff,ff,ff,ff,ff,ff,ff,ff,ff,ff,ff,ff,ff,ff,ff,ff,"
        "70,69,80,e7,77,b1,3a,68,c0,a6,c1,04,"
        "ff,ff,ff,ff,ff,7f,fd,ff,ff,ff,ff,ff,ff,ff,ff,ff,ff,ff,ff,ff,ff,ff,ff,ff,ff,ff,ff,"
        "64,0a,01,30,38"
    )
    assert isinstance(msg, NMEA2000Message)
    assert msg.PGN == 129808
    assert msg.description == "DSC Distress Call Information"

    # Check DECIMAL fields
    decimal_fields = [f for f in msg.fields if f.type == FieldTypes.DECIMAL]
    assert len(decimal_fields) == 2

    addr_field = msg.get_field_by_id("dscMessageAddress")
    assert addr_field is not None
    assert addr_field.type == FieldTypes.DECIMAL
    assert isinstance(addr_field.value, int)

    mmsi_field = msg.get_field_by_id("mmsiOfShipInDistress")
    assert mmsi_field is not None
    assert mmsi_field.type == FieldTypes.DECIMAL

    # Verify surrounding fields
    assert msg.get_field_by_id("dscFormat").value == "Distress"
    assert msg.get_field_by_id("dscCategory").value == "Distress"


def test_field_is_numeric():
    """Test NMEA2000Field.is_numeric returns True only for NUMBER, FLOAT, and DECIMAL types."""
    # Numeric types
    assert NMEA2000Field("v", type=FieldTypes.NUMBER).is_numeric is True
    assert NMEA2000Field("v", type=FieldTypes.FLOAT).is_numeric is True
    assert NMEA2000Field("v", type=FieldTypes.DECIMAL).is_numeric is True

    # Non-numeric types
    assert NMEA2000Field("v", type=FieldTypes.LOOKUP).is_numeric is False
    assert NMEA2000Field("v", type=FieldTypes.STRING_LZ).is_numeric is False
    assert NMEA2000Field("v", type=FieldTypes.BINARY).is_numeric is False
    assert NMEA2000Field("v", type=FieldTypes.RESERVED).is_numeric is False
    assert NMEA2000Field("v", type=FieldTypes.TIME).is_numeric is False
    assert NMEA2000Field("v", type=FieldTypes.DATE).is_numeric is False

    # is_numeric should not depend on value being None
    field = NMEA2000Field(
        "voltage", type=FieldTypes.NUMBER, value=None, unit_of_measurement="V"
    )
    assert field.is_numeric is True


def test_pgn_129540_five_sats_in_view():
    """Test that PGN 129540 with 5 sats_in_view returns 5 repeating field entries."""

    def make_sat(prn, elev_raw, azim_raw, snr_raw, rr_raw, status):
        """Build 12-byte repeating entry for one satellite."""
        reserved = 0xF
        return (
            bytes([prn])
            + struct.pack("<h", elev_raw)
            + struct.pack("<H", azim_raw)
            + struct.pack("<h", snr_raw)
            + struct.pack("<i", rr_raw)
            + bytes([(reserved << 4) | status])
        )

    header = bytes(
        [
            42,  # SID = 42
            0xFD,  # range_residual_mode=1 (bits 0-1), reserved=0x3F (bits 2-7)
            5,  # sats_in_view = 5
        ]
    )

    sats = [
        make_sat(
            prn=1, elev_raw=5000, azim_raw=10000, snr_raw=3000, rr_raw=0, status=1
        ),
        make_sat(
            prn=5, elev_raw=3000, azim_raw=20000, snr_raw=2500, rr_raw=100, status=2
        ),
        make_sat(
            prn=10, elev_raw=8000, azim_raw=4000, snr_raw=3500, rr_raw=200, status=3
        ),
        make_sat(
            prn=20, elev_raw=1000, azim_raw=50000, snr_raw=2000, rr_raw=500, status=0
        ),
        make_sat(
            prn=31, elev_raw=10000, azim_raw=5000, snr_raw=4000, rr_raw=1000, status=1
        ),
    ]

    payload = header + b"".join(sats)
    data_raw = int.from_bytes(payload, byteorder="little")
    data_length_bits = len(payload) * 8

    msg = pgns.decode_pgn_129540(data_raw, data_length_bits)

    assert msg.PGN == 129540
    assert msg.id == "gnssSatsInView"

    # Header fields
    sid_field = msg.get_field_by_id("sid")
    assert sid_field.value == 42

    sats_in_view_field = msg.get_field_by_id("satsInView")
    assert sats_in_view_field.value == 5

    # Repeating fields should be in a single '##list##' field with 5 entries
    repeat_length = msg.get_list_field_size()
    assert repeat_length == 5, f"Expected 5 satellites, got {repeat_length}"

    # Verify decoded values for each satellite
    expected = [
        {
            "prn": 1,
            "elevation": 0.5,
            "azimuth": 1.0,
            "snr": 30.0,
            "rangeResiduals": 0.0,
        },
        {
            "prn": 5,
            "elevation": 0.3,
            "azimuth": 2.0,
            "snr": 25.0,
            "rangeResiduals": 0.001,
        },
        {
            "prn": 10,
            "elevation": 0.8,
            "azimuth": 0.4,
            "snr": 35.0,
            "rangeResiduals": 0.002,
        },
        {
            "prn": 20,
            "elevation": 0.1,
            "azimuth": 5.0,
            "snr": 20.0,
            "rangeResiduals": 0.005,
        },
        {
            "prn": 31,
            "elevation": 1.0,
            "azimuth": 0.5,
            "snr": 40.0,
            "rangeResiduals": 0.01,
        },
    ]
    for i in range(5):
        assert msg.get_list_field_by_id(i, "prn").value == expected[i]["prn"], (
            f"Sat {i} PRN mismatch"
        )
        assert msg.get_list_field_by_id(i, "elevation").value == pytest.approx(
            expected[i]["elevation"]
        ), f"Sat {i} elevation mismatch"
        assert msg.get_list_field_by_id(i, "azimuth").value == pytest.approx(
            expected[i]["azimuth"]
        ), f"Sat {i} azimuth mismatch"
        assert msg.get_list_field_by_id(i, "snr").value == pytest.approx(
            expected[i]["snr"]
        ), f"Sat {i} SNR mismatch"
        assert msg.get_list_field_by_id(i, "rangeResiduals").value == pytest.approx(
            expected[i]["rangeResiduals"]
        ), f"Sat {i} rangeResiduals mismatch"


def test_pgn_129540_apply_preferred_units_to_list_fields():
    """Test that apply_preferred_units converts ANGLE fields inside repeating list entries."""
    decoder = _get_decoder(
        preferred_units={PhysicalQuantities.ANGLE: "deg"}, already_combined=True
    )
    msg = decoder.decode(
        "2025-01-01T00:00:00.000Z,6,129540,1,255,27,"
        "00,fd,02,01,88,13,10,27,b8,0b,00,00,00,00,f1,"
        "05,b8,0b,20,4e,c4,09,64,00,00,00,f2"
    )
    assert isinstance(msg, NMEA2000Message)
    assert msg.PGN == 129540
    assert msg.get_list_field_size() == 2

    # Elevation and azimuth should be converted from radians to degrees
    assert msg.get_list_field_by_id(0, "elevation").unit_of_measurement == "Deg"
    assert msg.get_list_field_by_id(0, "elevation").value == round(math.degrees(0.5), 0)
    assert msg.get_list_field_by_id(0, "azimuth").unit_of_measurement == "Deg"
    assert msg.get_list_field_by_id(0, "azimuth").value == round(math.degrees(1.0), 0)

    assert msg.get_list_field_by_id(1, "elevation").unit_of_measurement == "Deg"
    assert msg.get_list_field_by_id(1, "elevation").value == round(math.degrees(0.3), 0)
    assert msg.get_list_field_by_id(1, "azimuth").unit_of_measurement == "Deg"
    assert msg.get_list_field_by_id(1, "azimuth").value == round(math.degrees(2.0), 0)

    # SNR should be unaffected (not an ANGLE)
    assert msg.get_list_field_by_id(0, "snr").value == pytest.approx(30.0)
    assert msg.get_list_field_by_id(0, "snr").unit_of_measurement == "dB"
