from __future__ import annotations

import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from homelab.pipelines.db import Base, PipelineDag, PipelineEdge, PipelineNode
from homelab.pipelines.persist import PipelineService
from homelab.pipelines.step import Step


def _dummy():
    return None


@pytest.fixture
def session():
    engine = create_engine("sqlite://", echo=False)
    Base.metadata.create_all(engine)
    _Session = sessionmaker(bind=engine)
    s = _Session()
    yield s
    s.close()
    engine.dispose()


class TestPipelineDagModel:
    def test_create_dag(self, session: Session):
        dag = PipelineDag(org="myorg", repo="myrepo", branch="main")
        session.add(dag)
        session.commit()

        assert dag.id is not None
        assert isinstance(dag.id, str)
        assert len(dag.id) == 36  # UUID string format
        assert dag.org == "myorg"
        assert dag.repo == "myrepo"
        assert dag.branch == "main"

    def test_dag_default_branch(self, session: Session):
        dag = PipelineDag(org="org", repo="repo")
        session.add(dag)
        session.commit()

        assert dag.branch == "main"

    def test_uq_org_repo_branch(self, session: Session):
        dag1 = PipelineDag(org="o", repo="r", branch="main")
        session.add(dag1)
        session.commit()

        dag2 = PipelineDag(org="o", repo="r", branch="develop")
        session.add(dag2)
        session.commit()

        dag_dupe = PipelineDag(org="o", repo="r", branch="main")
        session.add(dag_dupe)
        with pytest.raises(IntegrityError):
            session.commit()
        session.rollback()


class TestPipelineNodeModel:
    def test_create_node(self, session: Session):
        dag = PipelineDag(org="o", repo="r", branch="main")
        session.add(dag)
        session.commit()

        node = PipelineNode(
            dag_id=dag.id,
            step_name="step_1",
            step_type="transform",
            source_path="/tmp/test.py",
            node_metadata={"inputs": ["ds_a"], "outputs": ["ds_b"]},
        )
        session.add(node)
        session.commit()

        assert node.id is not None
        assert isinstance(node.id, str)
        assert len(node.id) == 36
        assert node.step_name == "step_1"
        assert node.dag_id == dag.id

    def test_node_cascade_delete(self, session: Session):
        dag = PipelineDag(org="o", repo="r")
        session.add(dag)
        session.commit()

        node = PipelineNode(dag_id=dag.id, step_name="n1")
        session.add(node)
        session.commit()

        session.delete(dag)
        session.commit()

        nodes = session.query(PipelineNode).all()
        assert len(nodes) == 0


class TestPipelineEdgeModel:
    def test_create_edge(self, session: Session):
        dag = PipelineDag(org="o", repo="r")
        session.add(dag)
        session.commit()

        node_a = PipelineNode(dag_id=dag.id, step_name="a")
        node_b = PipelineNode(dag_id=dag.id, step_name="b")
        session.add_all([node_a, node_b])
        session.commit()

        edge = PipelineEdge(
            dag_id=dag.id,
            source_node_id=node_a.id,
            target_node_id=node_b.id,
        )
        session.add(edge)
        session.commit()

        assert edge.id is not None
        assert edge.source_node_id == node_a.id
        assert edge.target_node_id == node_b.id


class TestRelationships:
    def test_dag_nodes_relationship(self, session: Session):
        dag = PipelineDag(org="o", repo="r")
        session.add(dag)
        session.commit()

        n1 = PipelineNode(dag_id=dag.id, step_name="n1")
        n2 = PipelineNode(dag_id=dag.id, step_name="n2")
        session.add_all([n1, n2])
        session.commit()
        session.refresh(dag)

        assert len(dag.nodes) == 2
        assert {n.step_name for n in dag.nodes} == {"n1", "n2"}

    def test_dag_edges_relationship(self, session: Session):
        dag = PipelineDag(org="o", repo="r")
        session.add(dag)
        session.commit()

        na = PipelineNode(dag_id=dag.id, step_name="a")
        nb = PipelineNode(dag_id=dag.id, step_name="b")
        session.add_all([na, nb])
        session.commit()

        edge = PipelineEdge(dag_id=dag.id, source_node_id=na.id, target_node_id=nb.id)
        session.add(edge)
        session.commit()
        session.refresh(dag)

        assert len(dag.edges) == 1


class TestPipelineService:
    def test_build_and_store(self, session: Session):
        svc = PipelineService(session)
        step_a = Step(name="step_a", inputs=["ds_raw"], outputs=["ds_clean"], func=_dummy, source_path=__file__)
        step_b = Step(name="step_b", inputs=["ds_clean"], outputs=["ds_result"], func=_dummy, source_path=__file__)

        pipeline = svc.build_and_store("myorg", "myrepo", "main", [step_a, step_b])

        assert pipeline.org == "myorg"
        assert pipeline.repo == "myrepo"
        assert pipeline.branch == "main"

        result = svc.get_pipeline("myorg", "myrepo", "main")
        assert result is not None
        assert len(result["nodes"]) == 2
        assert len(result["edges"]) == 1
        node_names = {n["step_name"] for n in result["nodes"]}
        assert node_names == {"step_a", "step_b"}
        assert result["edges"][0]["source_node_id"] != result["edges"][0]["target_node_id"]

    def test_unique_constraint(self, session: Session):
        svc = PipelineService(session)
        svc.build_and_store("o", "r", "main", [])
        with pytest.raises(IntegrityError):
            svc.build_and_store("o", "r", "main", [])

    def test_get_pipeline_not_found(self, session: Session):
        svc = PipelineService(session)
        assert svc.get_pipeline("nonexistent", "repo", "main") is None

    def test_list_pipelines(self, session: Session):
        svc = PipelineService(session)
        assert svc.list_pipelines() == []

        step_a = Step(name="step_a", inputs=[], outputs=["ds_a"], func=_dummy, source_path=__file__)
        svc.build_and_store("org1", "repo1", "main", [step_a])
        svc.build_and_store("org2", "repo2", "main", [step_a])

        pipelines = svc.list_pipelines()
        assert len(pipelines) == 2
        orgs = {p["org"] for p in pipelines}
        assert orgs == {"org1", "org2"}

    def test_delete_pipeline(self, session: Session):
        svc = PipelineService(session)
        step_a = Step(name="step_a", inputs=[], outputs=["ds_a"], func=_dummy, source_path=__file__)
        svc.build_and_store("org", "repo", "main", [step_a])

        assert svc.delete_pipeline("org", "repo", "main") is True
        assert svc.get_pipeline("org", "repo", "main") is None
        assert svc.delete_pipeline("org", "repo", "main") is False

    def test_cycle_detection(self, session: Session):
        svc = PipelineService(session)

        def dummy():
            return None

        steps = [
            Step(name="step_x", inputs=["ds_b"], outputs=["ds_a"], func=dummy, source_path=__file__),
            Step(name="step_y", inputs=["ds_a"], outputs=["ds_b"], func=dummy, source_path=__file__),
        ]

        with pytest.raises(ValueError, match="cycle"):
            svc.build_and_store("org", "repo", "main", steps)
