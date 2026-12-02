def normalize_hardware_channel(channel: str | None, fallback: str) -> str:
    """
    Normalize EPICS drive hardware channel values to two-digit PV path components.
    E.g. Axis_01 has 1 for the passed-in index, after formatting it -> TST:UM:MMS:01.
    Where 01 is the padded object.

    Parameters
    ----------
    channel : str | None
        EPICS channel value to normalize.
    fallback : str
        Value to use when channel is empty.

    Returns
    -------
    str
        Two-digit channel string, or the stripped and zero-filled channel value.
    """
    if not channel:
        channel = fallback
    channel = str(channel).strip()
    try:
        return f"{int(float(channel)):02}"
    except ValueError:
        return channel.zfill(2)


def normalize_hardware_id(hardware_id):
    """
    Normalize EPICS hardware IDs for PV prefix matching.

    Parameters
    ----------
    hardware_id : Any
        EPICS hardware ID value to normalize.

    Returns
    -------
    str
        Stripped hardware ID, or "None" when missing.
    """
    if not hardware_id:
        return "None"
    return str(hardware_id).strip()


def hardware_prefix_for_coe(prefix_name, hardware_id, hardware_channel):
    """
    Return the hardware prefix for COE PV matching.

    Parameters
    ----------
    prefix_name : str
        Base PV prefix (e.g., "RIX:UM1").
    hardware_id : str
        Hardware ID with slot (e.g., "EL7062_1").
    hardware_channel : str
        Hardware channel from SelG:MAIN_RBV (e.g., "01").

    Returns
    -------
    str
        COE prefix for matching COE parameters
        (e.g., "RIX:UM1:EL7062:01:COE:01").

    Examples
    --------
    >>> hardware_prefix_for_coe("RIX:UM1", "EL7062_1", "01")
    "RIX:UM1:EL7062:01:COE:01"

    >>> hardware_prefix_for_coe("RIX:UM1", "EL5042_2", "02")
    "RIX:UM1:EL5042:02:COE:02"
    """
    hardware_type, separator, hardware_slot = hardware_id.partition("_")
    if separator:
        hardware_slot_padded = normalize_hardware_channel(
            hardware_slot, hardware_channel
        )
        hardware_channel_padded = normalize_hardware_channel(
            hardware_channel, hardware_channel
        )
        return f"{prefix_name}:{hardware_type}:{hardware_slot_padded}:COE:{hardware_channel_padded}"

    return f"{prefix_name}:{hardware_id}:{hardware_channel}:COE:{hardware_channel}"


def remove_name_rbv(pv_name):
    """
    Remove the ':Name_RBV' suffix from a PV name if present.

    Parameters
    ----------
    pv_name : str
        PV name to process.

    Returns
    -------
    str
        PV name without ':Name_RBV', or the original PV name.
    """
    return pv_name.removesuffix(":Name_RBV")
