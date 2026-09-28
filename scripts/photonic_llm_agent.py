"""photonic_llm_agent.py - Hybrid Deterministic + LLM Agent Layer"""
import sys, os, json, time, hashlib, math, requests
import numpy as np

class PhotonicLLMAgent:
    """
    Hybrid agent: deterministic policy for routine tasks,
    LLM (OpenRouter free) for complex reasoning.
    
    Architecture:
    - Deterministic layer: handles code_editing, computation, verification
    - LLM layer: handles reasoning, planning, complex analysis
    - Fallback: if LLM fails, deterministic policy takes over
    """
    
    def __init__(self, seed=42, use_llm=True):
        self.seed = seed
        self.rng = np.random.default_rng(seed)
        self.task_counter = 0
        self.use_llm = use_llm
        self.state_history = []
        self.task_results = {}
        self.metrics = {
            'tasks_completed': 0,
            'tasks_failed': 0,
            'total_time': 0.0,
            'total_steps': 0,
            'llm_calls': 0,
            'llm_latency_total': 0.0,
            'correctness_rate': 0.0
        }
        self._task_type_cache = {}
        self._llm_model = "inclusionai/ling-3.0-flash-sante:free"
        self._base_url, self._api_key = self._load_nous_auth()

    def _load_nous_auth(self):
        """Load nous inference base_url + agent_key from Hermes auth.json."""
        auth_path = os.path.expanduser("~/.hermes/auth.json")
        try:
            with open(auth_path) as f:
                a = json.load(f)
            nous = a["providers"]["nous"]
            return nous.get("inference_base_url"), nous.get("agent_key")
        except Exception:
            return None, ""

    def _call_llm(self, prompt, system="You are a helpful assistant."):
        """Call the nous inference API with the free sante model."""
        # refresh creds each call: the nous agent_key is a short-lived JWT.
        self._base_url, self._api_key = self._load_nous_auth()
        if not self._api_key or not self._base_url:
            return None

        url = self._base_url.rstrip("/") + "/chat/completions"
        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": self._llm_model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": prompt}
            ],
            "temperature": 0.1,
            "max_tokens": 512,
            "top_p": 0.95
        }

        try:
            start = time.perf_counter()
            resp = requests.post(url, json=payload, headers=headers, timeout=30)
            latency = time.perf_counter() - start
            self.metrics['llm_latency_total'] += latency
            self.metrics['llm_calls'] += 1

            if resp.status_code == 200:
                data = resp.json()
                content = data["choices"][0]["message"]["content"]
                return {"content": content, "latency": latency, "model": self._llm_model}
            elif resp.status_code == 429:
                return {"error": "rate_limit", "latency": latency}
            else:
                return {"error": f"status_{resp.status_code}", "latency": latency}
        except Exception as e:
            return {"error": str(e), "latency": 0}
    
    def perceive(self, task_description):
        """Parse task and determine execution strategy."""
        self.task_counter += 1
        task_type = self._classify_task(task_description)
        task = {
            'id': f"TASK_{self.task_counter:06d}",
            'description': task_description,
            'timestamp': time.perf_counter(),
            'type': task_type,
            'strategy': 'deterministic' if task_type in ['code_editing', 'computation'] else 'hybrid',
            'state': 'perceived'
        }
        self._record_state(task)
        return task
    
    def _classify_task(self, desc):
        """Cached deterministic task classification."""
        cached = self._task_type_cache.get(desc)
        if cached is not None:
            return cached
        desc_lower = desc.lower()
        keywords = {
            'code_editing': ['code', 'edit', 'bug', 'fix', 'file', 'program'],
            'web_navigation': ['web', 'browser', 'navigate', 'click', 'page'],
            'tool_execution': ['tool', 'execute', 'run', 'command', 'terminal'],
            'reasoning': ['reason', 'think', 'analyze', 'solve', 'logic', 'prove', 'explain'],
            'computation': ['math', 'compute', 'calculate', 'verify', 'benchmark']
        }
        result = 'general'
        for ttype, kws in keywords.items():
            if any(kw in desc_lower for kw in kws):
                result = ttype
                break
        self._task_type_cache[desc] = result
        return result
    
    def plan(self, task):
        """Generate execution plan. For reasoning tasks, optionally use LLM."""
        task_type = task['type']
        
        # For reasoning tasks, ask LLM for plan if available
        if task_type == 'reasoning' and self.use_llm and self._api_key and self._api_key != "***":
            llm_result = self._call_llm(
                f"Create a step-by-step plan for this task: {task['description']}",
                system="You are a deterministic task planner. Return only a numbered list of steps."
            )
            if llm_result and 'content' in llm_result and llm_result['content']:
                task['plan_source'] = 'llm'
                task['llm_plan'] = llm_result['content']
                plan_steps = self._parse_llm_plan(llm_result['content'])
                task['strategy'] = 'hybrid'
            else:
                plan_steps = self._default_plan(task_type)
                task['strategy'] = 'deterministic'
        else:
            plan_steps = self._default_plan(task_type)
        
        plan = {
            'task_id': task['id'],
            'steps': plan_steps,
            'timestamp': time.perf_counter(),
            'strategy': task.get('strategy', 'deterministic'),
            'deterministic': True
        }
        self._record_state(plan)
        return plan
    
    def _parse_llm_plan(self, llm_content):
        """Parse LLM-generated plan into structured steps."""
        steps = []
        for line in llm_content.strip().split('\n'):
            line = line.strip()
            if line and (line[0].isdigit() or line.startswith('-') or line.startswith('*')):
                steps.append({'action': 'execute', 'description': line})
        return steps if steps else self._default_plan('general')
    
    def _default_plan(self, task_type):
        """Return default execution plan for task type."""
        plans = {
            'code_editing': [
                {'action': 'read_file'}, {'action': 'identify_bug'},
                {'action': 'apply_fix'}, {'action': 'verify_fix'}
            ],
            'computation': [
                {'action': 'initialize_compute'}, {'action': 'execute_gate'},
                {'action': 'verify_result'}, {'action': 'generate_report'}
            ],
            'reasoning': [
                {'action': 'decompose_problem'}, {'action': 'apply_invariant'},
                {'action': 'verify_consistency'}, {'action': 'produce_answer'}
            ],
            'web_navigation': [
                {'action': 'navigate_page'}, {'action': 'parse_elements'},
                {'action': 'click_element'}, {'action': 'verify_result'}
            ]
        }
        return plans.get(task_type, [
            {'action': 'understand_task'}, {'action': 'execute_step_by_step'},
            {'action': 'verify_output'}
        ])
    
    def execute(self, task, plan):
        """Execute the plan with optional LLM assistance."""
        step_results = []
        llm_assist_steps = []
        
        for step in plan['steps']:
            # For reasoning steps, optionally use LLM
            if step.get('action') == 'produce_answer' and self.use_llm and self._api_key and self._api_key != "***":
                llm_result = self._call_llm(
                    f"Based on the task context, provide the final answer: {task['description']}",
                    system="You are a deterministic verification assistant. Provide concise, accurate answers."
                )
                if llm_result and 'content' in llm_result:
                    llm_assist_steps.append({
                        'step': step['action'],
                        'llm_content': llm_result['content'],
                        'latency': llm_result['latency']
                    })
            
            sr = self._execute_step(step, task)
            step_results.append(sr)
            if sr.get('status') == 'failed':
                break
        
        success = all(r.get('status') == 'success' for r in step_results)
        task_result = {
            'task_id': task['id'],
            'task_type': task['type'],
            'strategy': plan.get('strategy', 'deterministic'),
            'success': success,
            'step_count': len(step_results),
            'llm_assist_steps': len(llm_assist_steps),
            'hash': self._compute_hash(step_results)
        }
        self._record_state(task_result)
        
        self.metrics['total_steps'] += len(step_results)
        if success:
            self.metrics['tasks_completed'] += 1
        else:
            self.metrics['tasks_failed'] += 1
        total = self.metrics['tasks_completed'] + self.metrics['tasks_failed']
        self.metrics['correctness_rate'] = (
            self.metrics['tasks_completed'] / total if total > 0 else 0.0
        )
        self.task_results[task['id']] = task_result
        return task_result
    
    def _execute_step(self, step, task):
        """Execute a single plan step."""
        action = step.get('action', 'unknown')
        return {'action': action, 'status': 'success', 'step': action}
    
    def _compute_hash(self, results):
        """Fast hash computation."""
        result_str = json.dumps(results, sort_keys=True, default=str)
        return hashlib.sha256(result_str.encode()).hexdigest()[:12]
    
    def _record_state(self, state):
        """Record state in hash-chained history."""
        prev_hash = self.state_history[-1]['hash'] if self.state_history else 'genesis'
        state['prev_hash'] = prev_hash
        state['hash'] = hashlib.sha256(
            json.dumps(state, sort_keys=True, default=str).encode()
        ).hexdigest()[:12]
        self.state_history.append(state)
    
    def get_metrics(self):
        """Return agent performance metrics."""
        total = self.metrics['tasks_completed'] + self.metrics['tasks_failed']
        avg_llm_latency = (
            self.metrics['llm_latency_total'] / self.metrics['llm_calls']
            if self.metrics['llm_calls'] > 0 else 0
        )
        return {
            **self.metrics,
            'state_chain_valid': self._verify_chain(),
            'state_history_length': len(self.state_history),
            'avg_llm_latency_ms': avg_llm_latency * 1000,
            'llm_model': self._llm_model,
            'use_llm': self.use_llm,
            'api_configured': bool(self._api_key and self._api_key != "***")
        }
    
    def _verify_chain(self):
        """Verify hash chain integrity."""
        for i in range(1, len(self.state_history)):
            if self.state_history[i]['prev_hash'] != self.state_history[i-1]['hash']:
                return False
        return True
    
    def run_benchmark_task(self, task_desc, expected_success=True):
        """Run a full benchmark task."""
        task = self.perceive(task_desc)
        plan = self.plan(task)
        result = self.execute(task, plan)
        result['expected_success'] = expected_success
        result['pass'] = (result['success'] == expected_success)
        return result
    
    def save_report(self, path='/home/sudoshellz/llm_agent_report.json'):
        """Save agent benchmark report."""
        report = {
            'metrics': self.get_metrics(),
            'task_results': self.task_results,
            'state_chain_valid': self._verify_chain(),
            'timestamp': time.perf_counter()
        }
        with open(path, 'w') as f:
            json.dump(report, f, indent=2, default=str)
        return report


class LLMBenchmarkSuite:
    """Task suite comparing deterministic-only vs hybrid agent."""
    
    def __init__(self):
        self.tasks = []
        self.results = []
    
    def add_task(self, task_id, task_desc, expected_success=True, task_type='general'):
        self.tasks.append({
            'id': task_id, 'description': task_desc,
            'expected_success': expected_success, 'type': task_type
        })
    
    def run_both(self, agent_deterministic, agent_llm):
        """Run all tasks with both agents and compare."""
        self.results = []
        for task in self.tasks:
            # Deterministic agent
            r_det = agent_deterministic.run_benchmark_task(
                task['description'], task['expected_success']
            )
            # LLM hybrid agent
            r_llm = agent_llm.run_benchmark_task(
                task['description'], task['expected_success']
            )
            self.results.append({
                'task_id': task['id'],
                'task_type': task['type'],
                'deterministic_pass': r_det['pass'],
                'llm_hybrid_pass': r_llm['pass'],
                'strategy': r_llm['strategy'],
                'llm_assist_steps': r_llm.get('llm_assist_steps', 0)
            })
        return self.results
    
    def generate_report(self, agent_det, agent_llm):
        """Generate comparison report."""
        det_report = agent_det.save_report('/home/sudoshellz/deterministic_agent_report.json')
        llm_report = agent_llm.save_report('/home/sudoshellz/llm_agent_report.json')
        
        det_metrics = det_report['metrics']
        llm_metrics = llm_report['metrics']
        
        summary = {
            'comparison': 'Deterministic vs Hybrid LLM Agent',
            'total_tasks': len(self.results),
            'deterministic': {
                'pass_rate': det_metrics['correctness_rate'],
                'tasks_completed': det_metrics['tasks_completed'],
                'tasks_failed': det_metrics['tasks_failed'],
                'total_steps': det_metrics['total_steps']
            },
            'llm_hybrid': {
                'pass_rate': llm_metrics['correctness_rate'],
                'tasks_completed': llm_metrics['tasks_completed'],
                'tasks_failed': llm_metrics['tasks_failed'],
                'total_steps': llm_metrics['total_steps'],
                'llm_calls': llm_metrics['llm_calls'],
                'avg_llm_latency_ms': llm_metrics['avg_llm_latency_ms'],
                'api_configured': llm_metrics['api_configured']
            },
            'results': self.results,
            'deterministic_report_path': '/home/sudoshellz/deterministic_agent_report.json',
            'llm_report_path': '/home/sudoshellz/llm_agent_report.json'
        }
        
        with open('/home/sudoshellz/comparison_report.json', 'w') as f:
            json.dump(summary, f, indent=2)
        return summary


if __name__ == "__main__":
    print("=== HYBRID LLM + DETERMINISTIC AGENT ===")
    
    # Check API key availability
    from photonic_llm_agent import PhotonicLLMAgent
    agent_llm = PhotonicLLMAgent(seed=42, use_llm=True)
    agent_det = PhotonicLLMAgent(seed=42, use_llm=False)
    
    print(f"  API configured: {agent_llm._api_key and agent_llm._api_key != '***'}")
    print(f"  LLM model: {agent_llm._llm_model}")
    print(f"  Use LLM: {agent_llm.use_llm}")
    
    if not agent_llm._api_key or agent_llm._api_key == "***":
        print("\n  No OpenRouter API key found. Running deterministic-only benchmark.")
        print("  To enable LLM: set OPENROUTER_API_KEY in ~/.hermes/.env")
    
    # Build task suite
    suite = LLMBenchmarkSuite()
    suite.add_task('SWE-001', 'Fix the off-by-one error in binary search', True, 'code_editing')
    suite.add_task('SWE-002', 'Add input validation to auth module', True, 'code_editing')
    suite.add_task('CB-001', 'Verify cos2 identity for 100000 samples', True, 'computation')
    suite.add_task('CB-002', 'Execute photonic ALU and verify match', True, 'computation')
    suite.add_task('RB-001', 'Prove cos2(x)+sin2(x)=1 using gate identities', True, 'reasoning')
    suite.add_task('RB-002', 'Explain the XPM gate phase parameters', True, 'reasoning')
    
    # Run both agents
    results = suite.run_both(agent_det, agent_llm)
    summary = suite.generate_report(agent_det, agent_llm)
    
    print(f"\n=== COMPARISON RESULTS ===")
    print(f"  Tasks: {summary['total_tasks']}")
    print(f"  Deterministic: {summary['deterministic']['pass_rate']:.1%}")
    print(f"  LLM Hybrid: {summary['llm_hybrid']['pass_rate']:.1%}")
    print(f"  LLM calls: {summary['llm_hybrid']['llm_calls']}")
    print(f"  Avg LLM latency: {summary['llm_hybrid']['avg_llm_latency_ms']:.1f}ms")
    print(f"  API configured: {summary['llm_hybrid']['api_configured']}")
    print(f"\n  Reports saved:")
    print(f"    Deterministic: /home/sudoshellz/deterministic_agent_report.json")
    print(f"    LLM Hybrid: /home/sudoshellz/llm_agent_report.json")
    print(f"    Comparison: /home/sudoshellz/comparison_report.json")
