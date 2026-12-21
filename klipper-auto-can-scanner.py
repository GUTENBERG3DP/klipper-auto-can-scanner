import sys
import os
import re
import shutil
import stat
import tempfile
from datetime import datetime
import json
import configparser
import subprocess
import logging

VERSION = "1.0rc1-20250119"
CONFIG_FILE = "./config.json"
LOG_FILE = "klipper-auto-can-scanner.log"
LOG_LEVEL = logging.INFO


logging.basicConfig(level=LOG_LEVEL,  handlers=[logging.FileHandler(LOG_FILE, mode='w'), logging.StreamHandler()], format="%(asctime)-15s %(levelname)-8s %(message)s")


def getCanDeviceUUIDs(scannerPath,timeout):
    deviceUUIDs = []
    try:
        result = subprocess.run(['bash', scannerPath], capture_output=True, text=True, timeout = timeout)

        # Check the output
        logging.info("ReturnCode : " + str(result.returncode))
        logging.info("Stdout : " + str(result.stdout))
        logging.info("Stderr : " + str(result.stderr))
        if result.returncode != 0:
            # e.g. the CAN interface does not exist or is down
            logging.error("CAN scan command failed with return code " + str(result.returncode))
            return False, deviceUUIDs

        lines = result.stdout.split("\n")
        logging.info("stdout line count : " + str(len(lines)))
        if len(lines) == 0:
            logging.info("No UUID found")
            return True, deviceUUIDs
        
        for line in lines:
            if "Found canbus_uuid=" in line and "Application: Klipper" in line:
                segments = line.split(" ")
                for segment in segments:
                    if "canbus_uuid=" in segment:
                        uuid = normalizeUUID(segment.replace("canbus_uuid=","").replace(",",""))
                        logging.info("Found " + uuid + " in stdout.")
                        deviceUUIDs.append(uuid)
        logging.info("Found " + str(len(deviceUUIDs)) + " UUID(s).")
        return True,deviceUUIDs
    except Exception as e:
        logging.error("Get CAN device UUIDs error : " + str(e))
        return False, []

def readServiceConfig(configFile):
    try:
        with open(configFile) as serviceConfig:
            serviceConfigJson = json.loads(serviceConfig.read())
            hasError = False

            if type(serviceConfigJson["klipperConfigFile"]) != str or serviceConfigJson["klipperConfigFile"] == "":
                logging.error("Invalid config : klipperConfigFile")
                hasError = True

            if type(serviceConfigJson["backupKlipperConfig"]) != bool:
                logging.error("Invalid config : backupKlipperConfig")
                hasError = True

            if type(serviceConfigJson["scannerPath"]) != str or serviceConfigJson["scannerPath"] == "":
                logging.error("Invalid config : scannerPath")
                hasError = True
        
            if type(serviceConfigJson["scanTimeout"]) != int:
                logging.error("Invalid config : scanTimeout")
                hasError = True

            if type(serviceConfigJson["restartKlipper"]) != bool:
                logging.error("Invalid config : restartKlipper")
                hasError = True

            if type(serviceConfigJson["mainMcuUsingCan"]) != bool:
                logging.error("Invalid config : mainMcuUsingCan")
                hasError = True

            if type(serviceConfigJson["deviceConfigName"]) != str or serviceConfigJson["deviceConfigName"] == "":
                logging.error("Invalid config : deviceConfigName")
                hasError = True

            if type(serviceConfigJson["blackList"]) != list:
                logging.error("Invalid config : ")
                hasError = True

            if type(serviceConfigJson["whiteList"]) != list:
                logging.error("Invalid config : ")
                hasError = True

            return not hasError,serviceConfigJson
    except Exception as e:
        logging.error("Failed to read service config : " + str(e))
        return False,None
    return False,None

def normalizeUUID(uuid):
    return uuid.strip().lower()

def parseKlipperConfig(text):
    # Parse with the same rules as Klipper (klippy/configfile.py):
    # duplicate options and sections are allowed (the last one wins),
    # and '#' or ';' after a space starts an inline comment.
    config = configparser.RawConfigParser(strict=False, inline_comment_prefixes=(';', '#'))
    config.read_string(text)
    return config

def configToDict(config):
    return {section: dict(config.items(section)) for section in config.sections()}

def readKlipperConfig(configFile):
    try:
        with open(configFile, encoding="utf-8", newline="") as printerCfg:
            text = printerCfg.read()
        config = parseKlipperConfig(text)
        if len(config.sections()) == 0:
            return False, None, None
        return True, config, text
    except Exception as e:
        logging.error("Failed to read klipper config : " + str(e))
        return False, None, None

SECTION_HEADER_RE = re.compile(r"^\[(?P<name>[^\]]+)\]")
UUID_OPTION_RE = re.compile(r"^(?P<head>canbus_uuid\s*[:=]\s*)(?P<value>[^\s#;]+)(?P<tail>.*)$", re.IGNORECASE)

def replaceCanbusUUID(text, sectionName, newUUID):
    # Change only the value on the canbus_uuid line of [sectionName] and keep
    # every other byte of printer.cfg (comments, layout, SAVE_CONFIG block).
    # Only lines starting at column 0 are looked at, so the contents of
    # multi-line values such as gcode: are never matched.
    lines = text.splitlines(True)
    currentSection = None
    targetIndex = None
    for index, line in enumerate(lines):
        header = SECTION_HEADER_RE.match(line)
        if header:
            currentSection = header.group("name")
        elif currentSection == sectionName and UUID_OPTION_RE.match(line.rstrip("\r\n")):
            targetIndex = index  # the last one wins, as in Klipper
    if targetIndex is None:
        return None
    line = lines[targetIndex]
    body = line.rstrip("\r\n")
    option = UUID_OPTION_RE.match(body)
    lines[targetIndex] = option.group("head") + newUUID + option.group("tail") + line[len(body):]
    return "".join(lines)

def fsyncDirectory(dirName):
    dirFd = os.open(dirName, os.O_RDONLY)
    try:
        os.fsync(dirFd)
    finally:
        os.close(dirFd)

def writeKlipperConfig(text, configFile):
    # Write a temporary file next to printer.cfg, flush it to the disk and
    # rename it over printer.cfg, so that a power cut leaves either the old or
    # the new file, never a truncated one. Owner and permissions are kept
    # (the service runs as root, printer.cfg belongs to the printer user).
    tmpPath = None
    try:
        path = os.path.realpath(configFile)
        dirName = os.path.dirname(path)
        st = os.stat(path)
        fd, tmpPath = tempfile.mkstemp(prefix=".klipper-auto-can-scanner-", suffix=".tmp", dir=dirName)
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as tmpFile:
            tmpFile.write(text)
            tmpFile.flush()
            os.fsync(tmpFile.fileno())
        os.chown(tmpPath, st.st_uid, st.st_gid)
        os.chmod(tmpPath, stat.S_IMODE(st.st_mode))
        os.replace(tmpPath, path)
        tmpPath = None
        fsyncDirectory(dirName)
        return True
    except Exception as e:
        logging.error("Failed to write klipper config : " + str(e))
        if tmpPath is not None:
            try:
                os.unlink(tmpPath)
            except OSError:
                pass
        return False

def backupKlipperConfig(configFile):
    baseName = str(os.path.dirname(configFile)) + "/" + "klipper-auto-can-scanner_backup-" + datetime.now().strftime('%Y%m%d-%H%M')
    savePath = baseName + "_printer.cfg"
    count = 2
    while os.path.exists(savePath):
        # do not overwrite a backup taken in the same minute
        savePath = baseName + "-" + str(count) + "_printer.cfg"
        count = count + 1
    logging.info("Save printer.cfg backup as " + savePath)
    try:
        st = os.stat(configFile)
        shutil.copy2(configFile, savePath)
        os.chown(savePath, st.st_uid, st.st_gid)
        with open(savePath, "rb") as backupFile:
            os.fsync(backupFile.fileno())
        return True
    except Exception as e:
        logging.error("Failed to save printer.cfg backup. Error : " + str(e))
        return False

def restartKlipper():
    try:
        # Restart the service
        subprocess.run(["systemctl", "restart", "klipper"], check=True)
        logging.info("Klipper restarted successfully.")
        return True
    except subprocess.CalledProcessError as e:
        logging.error("Failed to restart klipper. Error : " + str(e))
        return False


def main():
    SERVICE_CONFIG = None
    KLIPPER_CONFIG = None
    KLIPPER_CONFIG_TEXT = None
    MAIN_MCU_UUID = ""
    CURRENT_TOOLHEAD_UUID = ""

    # read service config
    success, SERVICE_CONFIG = readServiceConfig(CONFIG_FILE)
    if not success:
        logging.error("Cannot read service config file : " + CONFIG_FILE)
        sys.exit(1)

    # read current configs
    success, KLIPPER_CONFIG, KLIPPER_CONFIG_TEXT = readKlipperConfig(SERVICE_CONFIG["klipperConfigFile"])
    if not success:
        logging.error("Cannot read klipper config file : " + SERVICE_CONFIG["klipperConfigFile"])
        sys.exit(1)

    # current config content check
    if SERVICE_CONFIG["mainMcuUsingCan"]:
        if not KLIPPER_CONFIG.has_option("mcu","canbus_uuid"):
            logging.error("Invalid klipper config : [mcu]")
            sys.exit(1)
        else:
            MAIN_MCU_UUID = normalizeUUID(KLIPPER_CONFIG.get("mcu", "canbus_uuid"))
            logging.info("Current config main mcu UUID : " + MAIN_MCU_UUID)

    if not KLIPPER_CONFIG.has_option(SERVICE_CONFIG["deviceConfigName"],"canbus_uuid"):
        logging.error("Invalid klipper config : [" + SERVICE_CONFIG["deviceConfigName"] + "]")
        sys.exit(1)
    else:
        CURRENT_TOOLHEAD_UUID = normalizeUUID(KLIPPER_CONFIG.get(SERVICE_CONFIG["deviceConfigName"], "canbus_uuid"))
        logging.info("Current config toolhead mcu UUID : " + CURRENT_TOOLHEAD_UUID)

    success, deviceUUIDs = getCanDeviceUUIDs(SERVICE_CONFIG["scannerPath"],SERVICE_CONFIG["scanTimeout"])
    if not success:
        logging.error("CAN scan failed. printer.cfg is not changed.")
        sys.exit(1)
    if len(deviceUUIDs) == 0:
        logging.info("No CAN device found, or the devices are already configured.")
        sys.exit(0)
    else:
        logging.info("Found device UUID(s) : " + str(deviceUUIDs))


    DEVICE_FOUND = 0
    NEW_TOOLHEAD_UUID = ""
    for UUID in deviceUUIDs:
        if (UUID != MAIN_MCU_UUID) and (UUID != CURRENT_TOOLHEAD_UUID) and (UUID not in SERVICE_CONFIG["blackList"]) and (len(SERVICE_CONFIG["whiteList"]) == 0 or (UUID in SERVICE_CONFIG["whiteList"])):
            DEVICE_FOUND = DEVICE_FOUND + 1
            NEW_TOOLHEAD_UUID = UUID


    if DEVICE_FOUND == 0:
        logging.info("No suitable CAN device was found, or the devices are already configured.")
        sys.exit(0)

    if DEVICE_FOUND > 1:
        logging.error(str(DEVICE_FOUND) + " devices were found, but it cannot be determined which one is the correct device.")
        sys.exit(1)

    # A replaced toolhead means the old one is gone. If the configured toolhead
    # is still on the bus, the unknown device is something else: typically a
    # replaced main MCU (Klipper cannot reach the old main MCU, so it never
    # assigns the toolhead). Writing its UUID to the toolhead would be wrong.
    if CURRENT_TOOLHEAD_UUID in deviceUUIDs:
        logging.error("The configured toolhead " + CURRENT_TOOLHEAD_UUID + " is still on the CAN bus, so " + NEW_TOOLHEAD_UUID + " is not a replaced toolhead. Check [mcu] canbus_uuid. printer.cfg is not changed.")
        sys.exit(1)

    logging.info("Found suitable device UUID : " + NEW_TOOLHEAD_UUID)

    # make the new printer.cfg: only the canbus_uuid value of the toolhead changes
    NEW_CONFIG_TEXT = replaceCanbusUUID(KLIPPER_CONFIG_TEXT, SERVICE_CONFIG["deviceConfigName"], NEW_TOOLHEAD_UUID)
    if NEW_CONFIG_TEXT is None:
        logging.error("canbus_uuid line of [" + SERVICE_CONFIG["deviceConfigName"] + "] was not found in " + SERVICE_CONFIG["klipperConfigFile"])
        sys.exit(1)
    # check that Klipper would read the new file as the old one with only that value changed
    expectedConfig = configToDict(KLIPPER_CONFIG)
    expectedConfig[SERVICE_CONFIG["deviceConfigName"]]["canbus_uuid"] = NEW_TOOLHEAD_UUID
    if configToDict(parseKlipperConfig(NEW_CONFIG_TEXT)) != expectedConfig:
        logging.error("The edited printer.cfg would change more than the toolhead canbus_uuid. printer.cfg is not changed.")
        sys.exit(1)

    if SERVICE_CONFIG["backupKlipperConfig"]:
        success = backupKlipperConfig(SERVICE_CONFIG["klipperConfigFile"])
        if not success:
            logging.error("Failed to save printer.cfg backup")
            sys.exit(1)

    # write config file
    success = writeKlipperConfig(NEW_CONFIG_TEXT, SERVICE_CONFIG["klipperConfigFile"])
    if success:
        logging.info("Klipper configuration file updated successfully.")
    else:
        logging.error("Cannot update klipper configfile.")
        sys.exit(1)

    if SERVICE_CONFIG["restartKlipper"]:
        logging.info("Restarting klipper...")
        success = restartKlipper()
        if not success:
            logging.error("Cannot restart klipper service.")
            sys.exit(1)

    logging.info("New toolhead UUID has been updated : " + NEW_TOOLHEAD_UUID)
    logging.info("Done!")
    return 0


if __name__ == "__main__":
    main()
