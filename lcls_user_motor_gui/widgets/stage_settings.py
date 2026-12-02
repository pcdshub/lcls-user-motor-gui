import re
from pathlib import Path

from epics import caget
from pcdsutils.qt.designer_display import DesignerDisplay
from qtpy.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QGroupBox,
    QMessageBox,
    QPushButton,
)
from qtpy.uic import loadUi

from ..save_and_restore import (
    PVConfig,
    ValueConfig,
    config_to_file,
    get_live_config,
    put_live_config,
)
from .filtered_list import FilteredListWidget
from .normalize import (
    hardware_prefix_for_coe,
    normalize_hardware_channel,
    normalize_hardware_id,
)


class StageSettings(DesignerDisplay, QDialog):
    filename = "config_editor.ui"
    ui_dir = Path(__file__).parent / "./../ui"

    stage_list: QGroupBox
    comboBox_config_to_axis: QComboBox
    apply_config: QPushButton
    save_to_file: QPushButton
    axis_dropdown: QComboBox
    comboBox_convert_to_template: QComboBox
    pushButton_convert_to_template: QPushButton
    comboBox_existing_configs: QComboBox
    checkBox_use_existing_config: QCheckBox

    def __init__(self, user_input_widget, parent=None, logger=None):
        """Initialize stage settings dialog widgets and signal bindings."""
        super(StageSettings, self).__init__(parent)
        self.logger = logger
        self.user_input_widget = user_input_widget
        self.stage_list_widget = FilteredListWidget(self.stage_list)
        self.stage_list.layout().addWidget(self.stage_list_widget)
        self.load_configs_from_user_input()

        self.save_to_file.clicked.connect(self.axis_to_toml)
        self.apply_config.clicked.connect(self.apply_config_to_axis)
        self.pushButton_convert_to_template.clicked.connect(
            self.convert_axis_to_template
        )
        self.checkBox_use_existing_config.toggled.connect(
            self.update_existing_config_selector
        )
        self.update_existing_config_selector(
            self.checkBox_use_existing_config.isChecked()
        )

    def convert_axis_to_template(self):
        """Convert an axis or loaded value config into a reusable template file."""
        self.logger.debug("in convert_axis_to_template")
        axis_index = self.comboBox_convert_to_template.currentIndex()
        if axis_index < 0:
            QMessageBox.warning(self, "No axis selected", "Select an axis first.")
            return

        axis_name = self.comboBox_convert_to_template.currentText()
        axis_prefix = f"{self.user_input_widget.prefixName}:MMS:{axis_index + 1:02}:NC:"
        if self.checkBox_use_existing_config.isChecked():
            config_name = self.comboBox_existing_configs.currentText()
            if not config_name:
                QMessageBox.warning(
                    self, "No config selected", "Select an existing config first."
                )
                return

            config = self.user_input_widget.loaded_configs.get(config_name)
            if not isinstance(config, ValueConfig):
                QMessageBox.warning(
                    self,
                    "Invalid config",
                    "Selected config does not include saved values.",
                )
                return

            source_axis_prefix = self.get_config_axis_prefix(config)
            if (
                source_axis_prefix is not None
                and "axis_prefix" not in config.get_macros()
            ):
                config = config.configure_macros({"axis_prefix": source_axis_prefix})
            template_name = f"{config.name} Template"
            template_desc = config.desc
            default_filename = (
                Path(self.user_input_widget.loaded_config_path)
                / f"{Path(config_name).stem}_template.toml"
            )
        else:
            config = self.get_axis_pv_config(axis_index, axis_name, axis_prefix)
            if config is None:
                return
            template_name = f"{axis_name} Template"
            template_desc = config.desc
            default_filename = (
                Path(self.user_input_widget.loaded_config_path)
                / f"{axis_name}_template.toml"
            )

        dialog = QDialog(self)
        loadUi(str(self.ui_dir / "template_config.ui"), dialog)
        dialog.label_axis_value.setText(axis_name)
        dialog.lineEdit_template_name.setText(template_name)
        dialog.lineEdit_template_desc.setText(template_desc)
        dialog.lineEdit_template_file.setText(str(default_filename))

        def select_template_file():
            filename, _ = QFileDialog.getSaveFileName(
                dialog,
                "Save Template Config",
                dialog.lineEdit_template_file.text(),
                "TOML files (*.toml)",
            )
            if filename:
                dialog.lineEdit_template_file.setText(filename)

        dialog.pushButton_browse_template_file.clicked.connect(select_template_file)
        if dialog.exec_() != QDialog.Accepted:
            return

        filename = dialog.lineEdit_template_file.text().strip()
        if not filename:
            QMessageBox.warning(self, "No file selected", "Select a template file.")
            return

        template_config = get_live_config(
            config,
            macros={"axis_prefix": axis_prefix},
            as_template=True,
        )
        template_config.name = dialog.lineEdit_template_name.text().strip()
        template_config.desc = dialog.lineEdit_template_desc.text().strip()
        template_config.metadata = {
            **template_config.metadata,
            "axis": axis_name,
            "axis_index": axis_index + 1,
        }

        config_to_file(filename, template_config)
        self.user_input_widget.load_configs()
        self.load_configs_from_user_input()

    def get_axis_pv_config(
        self, axis_index: int, axis_name: str, axis_prefix: str
    ) -> PVConfig | None:
        """Build a PV-only config for writable NC parameters on one axis."""
        nc_name_pvs = [
            pv.strip()
            for pv in self.user_input_widget.ncList
            if re.search(axis_prefix + "[^:]+:Name_RBV", pv)
        ]

        data = []
        for name_pv in nc_name_pvs:
            nc_pv = name_pv.removesuffix(":Name_RBV")
            if self.user_input_widget.is_fixed_readonly(f"{nc_pv}:Acc_RBV"):
                continue

            data.append((f"{nc_pv}:Goal", f"{nc_pv}:Val_RBV"))

        if not data:
            QMessageBox.warning(
                self,
                "No writable NC parameters",
                "No non fixed read-only NC parameters found for this axis.",
            )
            return None

        return PVConfig(
            name=axis_name,
            desc=f"Writable NC parameters for {axis_name}",
            schema_ver=0,
            metadata={"axis": axis_name, "axis_index": axis_index + 1},
            data=data,
        )

    def update_existing_config_selector(self, checked: bool):
        """Enable and populate the existing config selector when requested."""
        self.comboBox_existing_configs.clear()
        if checked:
            self.comboBox_existing_configs.addItems(
                self.user_input_widget.stage_configs_widget.all_items()
            )
        self.comboBox_existing_configs.setEnabled(checked)

    def apply_config_to_axis(self):
        """Apply the selected value config to the selected target axis."""
        self.logger.info("in apply_config_to_axis")
        config_name = self.stage_list_widget.currentText()
        self.logger.debug(f"selected config: {config_name}")
        if not config_name:
            self.logger.warning("apply config requested with no config selected")
            QMessageBox.warning(self, "No config selected", "Select a config first.")
            return

        target_axis_index = self.comboBox_config_to_axis.currentIndex()
        target_axis_name = self.comboBox_config_to_axis.currentText()
        self.logger.debug(
            f"target axis index: {target_axis_index}, target axis: {target_axis_name}"
        )
        if target_axis_index < 0:
            self.logger.warning("apply config requested with no target axis selected")
            QMessageBox.warning(self, "No axis selected", "Select an axis first.")
            return

        config = self.user_input_widget.loaded_configs.get(config_name)
        self.logger.debug(f"loaded config type: {type(config)}")
        if not isinstance(config, ValueConfig):
            self.logger.warning(f"selected config is not ValueConfig: {config_name}")
            QMessageBox.warning(
                self,
                "Invalid config",
                "Selected config does not include saved values.",
            )
            return

        target_axis_prefix = (
            f"{self.user_input_widget.prefixName}:MMS:{target_axis_index + 1:02}:NC:"
        )
        source_axis_prefix = self.get_config_axis_prefix(config)
        self.logger.debug(f"source axis prefix: {source_axis_prefix}")
        self.logger.debug(f"target axis prefix: {target_axis_prefix}")
        self.logger.debug(f"config data rows: {len(config.data)}")

        macros = {"axis_prefix": target_axis_prefix}
        if source_axis_prefix is not None and "axis_prefix" not in config.get_macros():
            config = config.configure_macros({"axis_prefix": source_axis_prefix})

        applied_config = config.apply_macros(macros)
        for setpoint, readback, value in applied_config.data:
            self.logger.debug(
                f"applying config pv: setpoint={setpoint}, readback={readback}, value={value}"
            )

        self.logger.info(f"applying {len(config.data)} values to {target_axis_name}")
        put_live_config(applied_config)
        self.logger.info("finished apply_config_to_axis")

    def get_config_axis_prefix(self, config: ValueConfig) -> str | None:
        """Return the source axis NC PV prefix stored in or inferred from a config."""
        source_axis_index = config.metadata.get("axis_index")
        if source_axis_index is not None:
            return f"{self.user_input_widget.prefixName}:MMS:{int(source_axis_index):02}:NC:"
        pattern = re.compile(
            rf"{re.escape(self.user_input_widget.prefixName)}:MMS:\d{{2}}:NC:"
        )
        for tup in config.data:
            for elem in tup:
                if isinstance(elem, str):
                    match = pattern.search(elem)
                    if match is not None:
                        return match.group(0)
        return None

    def get_linked_drive_id(self, axis_index: int) -> str | None:
        """Get the hardware ID of the drive linked to an axis."""
        drive_id_pv = f"{self.user_input_widget.prefixName}:AXIS:0{axis_index + 1}:SelG:DRV:Id_RBV"
        try:
            drive_id = caget(drive_id_pv, as_string=True)
            self.logger.debug(f"Linked drive for axis {axis_index}: {drive_id}")
            return drive_id if drive_id and drive_id != "None" else None
        except Exception as e:
            self.logger.warning(f"Failed to get linked drive: {e}")
            return None

    def get_linked_drive_channel(self, axis_index: int) -> str:
        """Get the hardware channel of the drive linked to an axis."""
        drive_chan_pv = f"{self.user_input_widget.prefixName}:AXIS:0{axis_index + 1}:SelG:DRV:MAIN_RBV"
        try:
            channel = caget(drive_chan_pv, as_string=True)
            normalized = normalize_hardware_channel(channel, f"{axis_index + 1:02}")
            self.logger.debug(
                f"Linked drive channel for axis {axis_index}: {normalized}"
            )
            return normalized
        except Exception as e:
            self.logger.warning(f"Failed to get linked drive channel: {e}")
            return f"{axis_index + 1:02}"

    def get_linked_encoder_id(self, axis_index: int) -> str | None:
        """Get the hardware ID of the encoder linked to an axis."""
        enc_id_pv = f"{self.user_input_widget.prefixName}:AXIS:0{axis_index + 1}:SelG:ENC:Id_RBV"
        try:
            enc_id = caget(enc_id_pv, as_string=True)
            self.logger.debug(f"Linked encoder for axis {axis_index}: {enc_id}")
            return enc_id if enc_id and enc_id != "None" else None
        except Exception as e:
            self.logger.warning(f"Failed to get linked encoder: {e}")
            return None

    def get_linked_encoder_channel(self, axis_index: int) -> str:
        """Get the hardware channel of the encoder linked to an axis."""
        enc_chan_pv = f"{self.user_input_widget.prefixName}:AXIS:0{axis_index + 1}:SelG:ENC:MAIN_RBV"
        try:
            channel = caget(enc_chan_pv, as_string=True)
            normalized = normalize_hardware_channel(channel, f"{axis_index + 1:02}")
            self.logger.debug(
                f"Linked encoder channel for axis {axis_index}: {normalized}"
            )
            return normalized
        except Exception as e:
            self.logger.warning(f"Failed to get linked encoder channel: {e}")
            return f"{axis_index + 1:02}"

    def get_coe_pvs_for_hardware(
        self, hardware_id: str, hardware_channel: str, prefix_key: str = "coe_prefix"
    ) -> tuple[str, list[tuple[str, str]]]:
        """
        Get COE PV pairs (goal, readback) for a hardware device.

        Returns tuple of (coe_prefix, pv_data) where pv_data contains (setpoint, readback)
        tuples using template format with parameter name only.

        Args:
            hardware_id: Hardware ID with slot (e.g., "EL7062_1")
            hardware_channel: Hardware channel number (e.g., "01")
            prefix_key: Template variable name to use in placeholders (e.g., "drive_coe_prefix")

        Example:
            ("RIX:UM1:EL7062:01:COE:01", [("${drive_coe_prefix}:AppDel:Goal", "${drive_coe_prefix}:AppDel:Val_RBV")])
        """
        if not hardware_id:
            return "", []

        data = []
        # Normalize hardware ID and construct COE prefix (e.g., "RIX:UM1:EL7062:01:COE:01")
        normalized_id = normalize_hardware_id(hardware_id)
        coe_prefix = hardware_prefix_for_coe(
            self.user_input_widget.prefixName, normalized_id, hardware_channel
        )

        # Exclude DG (diagnostic) parameters: (?!.*:DG:)
        coe_pattern = re.compile(f"{re.escape(coe_prefix)}:(?!.*:DG:)[^:]+:Name_RBV$")

        self.logger.debug(f"Looking for COE PVs matching: {coe_pattern.pattern}")
        self.logger.debug(
            f"Total PVs in coeList: {len(self.user_input_widget.coeList)}"
        )

        for pv in self.user_input_widget.coeList:
            if coe_pattern.search(pv):
                self.logger.debug(f"Found matching COE PV: {pv}")
                coe_pv_base = pv.removesuffix(":Name_RBV")
                # Extract parameter name (everything after prefix)
                param_part = coe_pv_base[len(coe_prefix) :]  # e.g., ":AppDel"
                # Check if parameter is writable (not fixed/readonly)
                acc_pv = f"{coe_pv_base}:Acc_RBV"
                if not self.user_input_widget.is_fixed_readonly(acc_pv):
                    # Store as template using the specified prefix_key
                    data.append(
                        (
                            f"${{{prefix_key}}}{param_part}:Goal",
                            f"${{{prefix_key}}}{param_part}:Val_RBV",
                        )
                    )
                    self.logger.debug(f"Added writable COE param: {param_part}")
                else:
                    self.logger.debug(f"Skipped read-only COE param: {param_part}")

        self.logger.info(
            f"Found {len(data)} writable COE parameters for {hardware_id} at {coe_prefix}"
        )
        return coe_prefix, data

    def build_coe_config(self, axis_index: int, axis_name: str) -> PVConfig | None:
        """
        Build a config containing COE parameters for linked drive and encoder.

        Returns None if no COE parameters found.
        Stores drive_coe_prefix and encoder_coe_prefix in metadata (same value if identical).
        """
        data = []
        drive_coe_prefix = None
        encoder_coe_prefix = None

        # Get COE params for linked drive
        drive_id = self.get_linked_drive_id(axis_index)
        self.logger.debug(f"Retrieved drive_id: {drive_id}")
        if drive_id:
            drive_channel = self.get_linked_drive_channel(axis_index)
            self.logger.info(
                f"Including COE params for drive: {drive_id} channel {drive_channel}"
            )
            drive_coe_prefix, drive_coe_data = self.get_coe_pvs_for_hardware(
                drive_id, drive_channel, prefix_key="drive_coe_prefix"
            )
            self.logger.debug(f"Got {len(drive_coe_data)} drive COE params")
            data.extend(drive_coe_data)
        else:
            self.logger.debug("No drive linked to this axis")

        # Get COE params for linked encoder
        enc_id = self.get_linked_encoder_id(axis_index)
        self.logger.debug(f"Retrieved enc_id: {enc_id}")
        if enc_id:
            enc_channel = self.get_linked_encoder_channel(axis_index)
            self.logger.info(
                f"Including COE params for encoder: {enc_id} channel {enc_channel}"
            )
            encoder_coe_prefix, enc_coe_data = self.get_coe_pvs_for_hardware(
                enc_id, enc_channel, prefix_key="encoder_coe_prefix"
            )
            self.logger.debug(f"Got {len(enc_coe_data)} encoder COE params")
            data.extend(enc_coe_data)
        else:
            self.logger.debug("No encoder linked to this axis")

        if not data:
            self.logger.info("No linked drive/encoder or no writable COE parameters")
            return None

        self.logger.info(f"Built COE config with {len(data)} total PV pairs")

        # Build metadata with COE prefixes
        metadata = {
            "axis": axis_name,
            "axis_index": axis_index + 1,
            "drive_id": drive_id or "None",
            "encoder_id": enc_id or "None",
        }

        # Store COE prefixes (always store both explicitly)
        if drive_coe_prefix:
            metadata["drive_coe_prefix"] = drive_coe_prefix
        if encoder_coe_prefix:
            metadata["encoder_coe_prefix"] = encoder_coe_prefix

        return PVConfig(
            name=f"{axis_name} COE",
            desc=f"COE parameters for {axis_name} linked drive and encoder",
            schema_ver=0,
            metadata=metadata,
            data=data,
        )

    def axis_to_toml(self):
        """Save live NC and COE values for the selected axis to a TOML config."""
        axis_index = self.axis_dropdown.currentIndex()
        if axis_index < 0:
            QMessageBox.warning(self, "No axis selected", "Select an axis first.")
            return

        axis_name = self.user_input_widget.axis[axis_index]
        axis_prefix = f"{self.user_input_widget.prefixName}:MMS:{axis_index + 1:02}:NC:"
        self.logger.info(f"Saving config for axis {axis_index} ({axis_name})")

        # Get NC parameters
        pv_config = self.get_axis_pv_config(axis_index, axis_name, axis_prefix)
        if pv_config is None:
            return

        # Get COE parameters for linked drive and encoder
        self.logger.info(f"Building COE config for axis {axis_index}")
        coe_config = self.build_coe_config(axis_index, axis_name)
        if coe_config:
            self.logger.info(f"COE config built with {len(coe_config.data)} PV pairs")
        else:
            self.logger.info("No COE config built")

        filename, _ = QFileDialog.getSaveFileName(
            self,
            "Save Axis Config",
            str(Path(self.user_input_widget.loaded_config_path) / f"{axis_name}.toml"),
            "TOML files (*.toml)",
        )
        if not filename:
            return

        # Get live NC config
        config = get_live_config(
            pv_config,
            macros={"axis_prefix": axis_prefix},
            as_template=True,
        )

        # If COE config exists, add COE data to the main config
        if coe_config is not None:
            # Build macros for COE prefixes
            coe_macros = {}
            if coe_config.metadata.get("drive_coe_prefix"):
                coe_macros["drive_coe_prefix"] = coe_config.metadata["drive_coe_prefix"]
            if coe_config.metadata.get("encoder_coe_prefix"):
                coe_macros["encoder_coe_prefix"] = coe_config.metadata[
                    "encoder_coe_prefix"
                ]

            # Get COE config with values, using COE prefix macros for template substitution
            coe_live_config = get_live_config(
                coe_config, macros=coe_macros, as_template=True
            )
            self.logger.info(
                f"Saving {len(config.data)} NC params and {len(coe_live_config.data)} COE params"
            )
            # Combine NC and COE data into one config
            combined_data = list(config.data) + list(coe_live_config.data)
            combined_metadata = {**config.metadata}
            if coe_config.metadata.get("drive_id"):
                combined_metadata["drive_id"] = coe_config.metadata["drive_id"]
            if coe_config.metadata.get("encoder_id"):
                combined_metadata["encoder_id"] = coe_config.metadata["encoder_id"]
            if coe_config.metadata.get("drive_coe_prefix"):
                combined_metadata["drive_coe_prefix"] = coe_config.metadata[
                    "drive_coe_prefix"
                ]
            if coe_config.metadata.get("encoder_coe_prefix"):
                combined_metadata["encoder_coe_prefix"] = coe_config.metadata[
                    "encoder_coe_prefix"
                ]
            config = ValueConfig(
                name=config.name,
                desc=f"{config.desc}; COE parameters for linked hardware",
                schema_ver=config.schema_ver,
                metadata=combined_metadata,
                data=combined_data,
            )
        else:
            self.logger.info(f"Saving {len(config.data)} NC params (no linked COE)")

        config_to_file(filename, config)
        self.user_input_widget.load_configs()
        self.load_configs_from_user_input()

    def load_configs_from_user_input(self):
        """Refresh config and axis selectors from the owning user input widget."""
        self.stage_list_widget.clear_items()
        self.stage_list_widget.add_items(
            self.user_input_widget.stage_configs_widget.all_items()
        )
        axis_items = [
            self.user_input_widget.display_axis_ui.item(index).text()
            for index in range(self.user_input_widget.display_axis_ui.count())
        ]
        self.axis_dropdown.clear()
        self.axis_dropdown.addItems(axis_items)
        # self.axis_dropdown.setCurrentIndex(self.user_input_widget.display_axis_ui.currentRow())
        self.axis_dropdown.setCurrentIndex(0)
        self.comboBox_config_to_axis.clear()
        self.comboBox_config_to_axis.addItems(axis_items)
        self.comboBox_config_to_axis.setCurrentIndex(0)
        self.comboBox_convert_to_template.clear()
        self.comboBox_convert_to_template.addItems(axis_items)
        self.comboBox_convert_to_template.setCurrentIndex(0)
        self.update_existing_config_selector(
            self.checkBox_use_existing_config.isChecked()
        )

    def auth_file(self) -> str:
        """
        A template for the location of the iocmanager.auth config file.

        This file contains usernames, one per line, of users who are authorized
        to make changes to the hutch's main iocmanager.cfg configuration file
        (see attr:`CONFIG_FILE`).

        To complete this template, the %s must be replaced with the 3-letter hutch name.
        """
        return "/cds/group/pcds/pyps/apps/user_motor_gui/config/user_motor_gui.auth"

    def check_auth(self, user: str) -> bool:
        """
        Check if a user is authorized to apply changes.

        Parameters
        ----------
        user : str
            Username to check
        hutch : str
            Hutch to check for, such as xpp or tmo

        Returns
        -------
        auth_ok : bool
            True if the user is authorized, False otherwise.
        """
        with open(self.auth_file()) as fd:
            lines = fd.readlines()
        lines = [ln.strip() for ln in lines]
        for ln in lines:
            if ln == user:
                return True
        return False
