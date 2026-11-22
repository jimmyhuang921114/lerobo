"""GR00T fine-tuning modality config for the Isaac Lab right SO-101 dataset."""

from gr00t.configs.data.embodiment_configs import register_modality_config
from gr00t.data.embodiment_tags import EmbodimentTag
from gr00t.data.types import ActionConfig, ActionFormat, ActionRepresentation, ActionType, ModalityConfig


JOINT_GROUPS = ["single_arm", "gripper"]

register_modality_config(
    {
        "video": ModalityConfig(delta_indices=[0], modality_keys=["wrist", "table"]),
        "state": ModalityConfig(delta_indices=[0], modality_keys=JOINT_GROUPS),
        "action": ModalityConfig(
            delta_indices=list(range(16)),
            modality_keys=JOINT_GROUPS,
            action_configs=[
                ActionConfig(
                    rep=ActionRepresentation.ABSOLUTE,
                    type=ActionType.NON_EEF,
                    format=ActionFormat.DEFAULT,
                )
                for group in JOINT_GROUPS
            ],
        ),
        "language": ModalityConfig(delta_indices=[0], modality_keys=["annotation.human.task_description"]),
    },
    embodiment_tag=EmbodimentTag.NEW_EMBODIMENT,
)
