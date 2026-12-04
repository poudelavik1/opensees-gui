"""Helpers that generate common structures quickly."""

from dataclasses import dataclass

from .grid import GridSystem
from .model import Model


@dataclass
class FrameParameters:
    bays_x: int = 2
    bays_y: int = 2
    stories: int = 3
    bay_width_x: float = 6.0
    bay_width_y: float = 5.0
    story_height: float = 3.5
    E: float = 2.0e8
    G: float = 7.7e7
    column_A: float = 0.015
    column_Iy: float = 1.0e-4
    column_Iz: float = 3.0e-4
    column_J: float = 2.0e-6
    beam_A: float = 0.010
    beam_Iy: float = 1.0e-5
    beam_Iz: float = 2.5e-4
    beam_J: float = 1.0e-6
    lateral_load_per_floor: float = 50.0  # total Fx per floor, shared by its nodes
    gravity_per_node: float = 20.0        # downward Fz on every floor node


def build_frame(p: FrameParameters) -> Model:
    """A regular 3D moment frame with fixed bases. Z is vertical."""
    m = Model()
    m.grid = GridSystem.uniform(p.bays_x + 1, p.bay_width_x, p.bays_y + 1, p.bay_width_y,
                                p.stories, p.story_height)
    col = m.add_section(name="Column", E=p.E, G=p.G, A=p.column_A,
                        Iy=p.column_Iy, Iz=p.column_Iz, J=p.column_J)
    beam = m.add_section(name="Beam", E=p.E, G=p.G, A=p.beam_A,
                         Iy=p.beam_Iy, Iz=p.beam_Iz, J=p.beam_J)

    grid = {}
    for k in range(p.stories + 1):
        for j in range(p.bays_y + 1):
            for i in range(p.bays_x + 1):
                fix = (1,) * 6 if k == 0 else (0,) * 6
                node = m.add_node(i * p.bay_width_x, j * p.bay_width_y,
                                  k * p.story_height, fix)
                grid[i, j, k] = node.tag

    for k in range(1, p.stories + 1):
        for j in range(p.bays_y + 1):
            for i in range(p.bays_x + 1):
                m.add_element(grid[i, j, k - 1], grid[i, j, k], col.tag, "PDelta")
                if i < p.bays_x:
                    m.add_element(grid[i, j, k], grid[i + 1, j, k], beam.tag)
                if j < p.bays_y:
                    m.add_element(grid[i, j, k], grid[i, j + 1, k], beam.tag)

        floor_nodes = [grid[i, j, k] for j in range(p.bays_y + 1) for i in range(p.bays_x + 1)]
        fx = p.lateral_load_per_floor / len(floor_nodes)
        for tag in floor_nodes:
            if fx or p.gravity_per_node:
                m.add_load(tag, Fx=fx, Fz=-p.gravity_per_node)
    return m
