"""The step before each checkout of the workflows that check the repository out (tests.yml, release.yml, image.yml).
actions/checkout makes the repository with git init, and git on GitHub's Linux and macOS machines names no default
branch: it printed a hint in each of their jobs, "hint: Using 'master' as the name for the initial branch ... which
will suppress this warning" (rc7's run, 5 of its 8 jobs). The step right before each checkout names the branch.

    python3 -I -m unittest discover -s tests -p test_workflow_checkouts.py -v      (from the repository root)

Only text is read, so this module runs on Windows too.
"""
import os
import unittest

from release_trees import ROOT
from test_tests_workflow import GIT_BRANCH_STEP, RELEASE_WORKFLOW, WORKFLOW, block, keys, read, steps, top_level

IMAGE_WORKFLOW = os.path.join(ROOT, ".github", "workflows", "image.yml")


def before_checkouts(text):
    """For each checkout in a workflow's jobs, the step before it, as its lines (None where it is the job's first)."""
    jobs = dict(top_level(text))["jobs"]
    found = []
    for name in keys(jobs, 2):
        job = steps(block(jobs, f"  {name}:"))
        found += [job[index - 1] if index else None for index, step in enumerate(job)
                  if any("uses: actions/checkout@" in line for line in step)]
    return found


class Checkouts(unittest.TestCase):
    def test_git_names_its_default_branch_before_each_checkout_so_that_its_init_prints_no_hint(self):
        for path in (WORKFLOW, RELEASE_WORKFLOW, IMAGE_WORKFLOW):
            with self.subTest(os.path.basename(path)):
                found = before_checkouts(read(path))
                self.assertTrue(found)
                self.assertEqual(found, [GIT_BRANCH_STEP] * len(found))


if __name__ == "__main__":
    unittest.main()
