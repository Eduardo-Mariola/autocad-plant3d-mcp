"""A tiny ProcessPower.dcf with the tables and relations the pid_native queries use.

Two sheets on purpose named "P&ID - VC1.dwg" and "P&ID - VC10.dwg": a filter
"VC1" must not select VC10.
"""

import sqlite3

import pytest

SCHEMA = """
create table PnPDrawings (PnPID integer, "Dwg Name" text);
create table PnPDataLinks (RowId integer, DwgId integer, DwgHandleLow integer, RowClassName text);
create table PnPRowRelations (ROWID integer, RELID integer, RelationshipTypeName text);
create table EngineeringItems (PnPID integer, ClassName text);
create table Instrumentation (PnPID integer, Tag text, Area text, Type text, LoopNumber text);
create table HandValves (PnPID integer, Tag text, Code text, Number text);
create table Equipment (PnPID integer, Tag text, Type text, Number text);
create table Nozzles (PnPID integer, Tag text);
create table PipeLineGroup (PnPID integer, Tag text, LineNumber text, Service text,
                            NominalSize text, NominalSpec text);
create table PipeLines (PnPID integer, Tag text, Size text, Spec text);
create table SignalLines (PnPID integer, Tag text);
create table LineStartAsset (Line integer, Asset integer);
create table LineEndAsset (Line integer, Asset integer);
create table LineInlineAsset (Line integer, Asset integer);
create table LineNozzle (Line integer, Nozzle integer);
create table LineOffPageConnector (Line integer, OffPageConnector integer);
create table LineStartLine (Line1 integer, Line2 integer);
create table LineEndLine (Line1 integer, Line2 integer);
create table OffPageConnector (PnPID integer);
create table ConnectorsRelationship (Connector1 integer, Connector2 integer);
create table AssetOwnership (Owner integer, Owned integer);
create table AssetNonEngineeringRelationship (Asset integer, NonEngineering integer);
create table PnPPicklists (PnPID integer, PicklistName text);
create table PnPPicklistValues (PicklistId integer, PicklistValue text, PicklistValueDescription text);
"""


def _rel(con, relid, kind, *rows):
    for r in rows:
        con.execute("insert into PnPRowRelations values (?,?,?)", (r, relid, kind))


@pytest.fixture
def dcf_path(tmp_path):
    db = tmp_path / "ProcessPower.dcf"
    con = sqlite3.connect(db)
    con.executescript(SCHEMA)
    con.executemany("insert into PnPDrawings values (?,?)",
                    [(1, "P&ID - VC1.dwg"), (10, "P&ID - VC10.dwg")])
    links = [
        # VC1: pump, two instruments joined by a signal line, a third alone, two valves,
        # two process segments (one free at its end), one off-page connector
        (100, 1, 0x2A, "HorizontalCentrifugalPump"), (101, 1, 0x2B, "FieldMountedDiscreteInstrument"),
        (102, 1, 0x2C, "FieldMountedDCS"), (103, 1, 0x2D, "FieldMountedDiscreteInstrument"),
        (110, 1, 0x30, "GateValve"), (111, 1, 0x31, "GateValve"),
        (120, 1, 0x40, "Primary"), (121, 1, 0x41, "Primary"), (130, 1, 0x50, "Electrical"),
        (140, 1, 0x60, "OffPageConnector"), (150, 1, 0x70, "Annotation"),
        # VC10: one valve repeating a tag of VC1, one lost instrument
        (200, 10, 0x80, "GateValve"), (201, 10, 0x81, "FieldMountedDiscreteInstrument"),
    ]
    con.executemany("insert into PnPDataLinks values (?,?,?,?)", links)
    con.executemany("insert into EngineeringItems values (?,?)", [(r[0], r[3]) for r in links])
    con.executemany("insert into Equipment values (?,?,?,?)", [(100, "P-101", "P", "101")])
    con.executemany("insert into Instrumentation values (?,?,?,?,?)", [
        (101, "1-LT-1", "1", "LT", "1"), (102, "1-LIC-2", "1", "LIC", "2"),
        (103, "1-PI-3?", "1", "PI", "3"), (201, "10-TT-1", "10", "TT", "1")])
    con.executemany("insert into HandValves values (?,?,?,?)", [
        (110, "HA-105", "HA", "105"), (111, "HA-102", "HA", "102"), (200, "HA-105", "HA", "105")])
    con.executemany("insert into PipeLines values (?,?,?,?)", [
        (120, "x", '1/2"', "SS"), (121, "y", "", "")])
    con.executemany("insert into PipeLineGroup values (?,?,?,?,?,?)", [
        (500, "007", "007", "P", "", ""), (501, "003", "003", "", "", ""), (502, "001", "001", "", "", "")])
    con.executemany("insert into SignalLines values (?,?)", [(130, "")])
    con.executemany("insert into LineStartAsset values (?,?)", [(120, 100), (121, 110), (130, 101)])
    con.executemany("insert into LineEndAsset values (?,?)", [(120, 110), (130, 102)])
    con.executemany("insert into OffPageConnector values (?)", [(140,)])
    # parents: a nozzle of the pump, an actuator of a valve
    con.executemany("insert into AssetOwnership values (?,?)", [(100, 160)])
    con.executemany("insert into AssetNonEngineeringRelationship values (?,?)", [(110, 161)])
    _rel(con, 1, "LineStartAsset", 120, 100)
    _rel(con, 2, "LineEndAsset", 120, 110)
    _rel(con, 3, "LineStartAsset", 121, 110)
    _rel(con, 4, "LineStartAsset", 130, 101)
    _rel(con, 5, "LineEndAsset", 130, 102)
    _rel(con, 6, "PipeLineGroupRelationship", 500, 120)
    _rel(con, 7, "PipeLineGroupRelationship", 501, 121)
    _rel(con, 8, "AnnotationRelationship", 150, 100)
    con.executemany("insert into PnPPicklists values (?,?)", [(1, "Equipment_Types")])
    con.executemany("insert into PnPPicklistValues values (?,?,?)", [(1, "P", "Pumps"), (1, "T", "Towers")])
    con.commit()
    con.close()
    return str(db)
