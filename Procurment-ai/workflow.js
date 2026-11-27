/* GMT Procurement AI MVP - Workflow Orchestration */
(() => {
    "use strict";

    // ==========================================================================
    // WORKFLOW ORCHESTRATOR
    // ==========================================================================
    // Coordinates the end-to-end procurement workflow as specified in
    // Procurment-ai/Guide.md Section 6 (Updated end-to-end workflow).
    // AI SUPPORTS decisions; humans AUTHORIZE in backend.
    // ==========================================================================

    const WorkflowEngine = {
        // Workflow stages matching Guide.md Section 6
        stages: [
            "project-creation",
            "requirements-extraction",
            "legal-classification",
            "route-selection",
            "market-engagement",
            "tender-publication",
            "formal-evaluation",
            "award-transparency",
            "contract-management"
        ],

        // Current state
        currentStageIndex: 0,
        projectData: null,
        complianceData: null,

        // Initialize workflow with project data
        init: function(projectData) {
            this.projectData = projectData;
            this.currentStageIndex = 0;
            this.complianceData = null;
            this.publishStageUpdate();
        },

        // Move to next stage
        next: function() {
            if (this.currentStageIndex < this.stages.length - 1) {
                this.currentStageIndex++;
                this.publishStageUpdate();
                return true;
            }
            return false; // At end of workflow
        },

        // Move to previous stage
        prev: function() {
            if (this.currentStageIndex > 0) {
                this.currentStageIndex--;
                this.publishStageUpdate();
                return true;
            }
            return false;
        },

        // Get current stage
        getCurrentStage: function() {
            return {
                name: this.stages[this.currentStageIndex],
                index: this.currentStageIndex,
                total: this.stages.length
            };
        },

        // Submit current stage for compliance review
        submitStage: function(stageData) {
            // Run deterministic compliance checks
            this.complianceData = ComplianceEngine.checkRouteEligibility(
                complianceData.legalRegime,
                complianceData.valueData,
                this.projectData.proposedRoute || "open_competitive_tender"
            );

            // Check if human confirmation is needed
            if (this.complianceData.humanConfirmation === false) {
                // AI would not proceed - show warning
                UI.showWarning("AI cannot proceed - human confirmation required for this action");
                return false;
            }

            // Record audit
            ComplianceEngine.recordAudit({
                action: `stage_${this.stages[this.currentStageIndex]}`,
                projectId: this.projectData.id,
                stage: this.stages[this.currentStageIndex],
                compliance: this.complianceData,
                timestamp: new Date().toISOString()
            });

            this.publishStageUpdate();
            return true;
        },

        // Get compliance status for current stage
        getComplianceStatus: function() {
            if (!this.complianceData) return null;
            return {
                stage: this.stages[this.currentStageIndex],
                eligible: this.complianceData.eligible,
                message: this.complianceData.eligible
                    ? "AI recommendation: proceed with human approval"
                    : "Requires resolution before proceeding",
                justifications: this.complianceData.justifications,
                requirements: this.complianceData.requirements
            };
        },

        // Publish stage update to UI
        publishStageUpdate: function() {
            const stageInfo = this.getCurrentStage();
            const stageElement = document.querySelector(`.stage-${stageInfo.index + 1}`);

            // Update all stage indicators
            document.querySelectorAll(".workflow-stage").forEach(el => {
                el.classList.remove("active", "completed", "current");
            });

            // Mark stages up to current as completed
            document.querySelectorAll(".workflow-stage").forEach((el, i) => {
                if (i < this.currentStageIndex) {
                    el.classList.add("completed");
                }
            });

            // Mark current stage
            if (stageElement) {
                stageElement.classList.add("current");
            }

            // Update breadcrumb/nav
            const navItems = document.querySelectorAll(".nav-item");
            navItems.forEach((item, i) => {
                if (i < this.currentStageIndex + 1) {
                    item.classList.add("completed");
                }
                if (i === this.currentStageIndex) {
                    item.classList.add("current");
                }
            });
        }
    };

    // ==========================================================================
    // UI INTERACTIONS
    // ==========================================================================

    const UI = {
        // Show warning modal
        showWarning: function(message) {
            if (!document.getElementById("warning-modal")) {
                const modal = document.createElement("div");
                modal.id = "warning-modal";
                modal.style.cssText = `
                    position: fixed;
                    top: 0; left: 0; width: 100%; height: 100%;
                    background: rgba(0,0,0,0.5);
                    display: flex; align-items: center; justify-content: center;
                    z-index: 1000;
                `;
                modal.innerHTML = `
                    <div style="background: var(--secondary); padding: 40px; border-radius: 8px; color: var(--text-primary); max-width: 500px; width: 90%;">
                        <h3>⚠️ Human Confirmation Required</h3>
                        <p>${message}</p>
                        <button id="confirm-btn" style="margin-top: 20px; padding: 10px 20px; background: var(--accent); color: var(--primary); border: none; border-radius: 4px; cursor: pointer;">I Understand & Authorize</button>
                    </div>
                `;
                document.body.appendChild(modal);

                document.getElementById("confirm-btn").addEventListener("click", () => {
                    document.body.removeChild(modal);
                });
            }
        },

        // Update progress display
        updateProgress: function(percentage, stageName) {
            const progressBar = document.getElementById("progress-bar");
            const progressText = document.getElementById("progress-text");

            if (progressBar) {
                progressBar.style.width = `${percentage}%`;
            }
            if (progressText) {
                progressText.textContent = `${percentage}% - ${stageName}`;
            }
        },

        // Display compliance results
        displayCompliance: function(complianceData) {
            const container = document.getElementById("compliance-results");
            if (!container) return;

            container.innerHTML = `
                <div class="result-card">
                    <h4>Stage: ${complianceData.stage}</h4>
                    <p><strong>Eligible: ${complianceData.eligible ? "YES" : "NO"}</strong></p>
                    ${complianceData.eligible ? "" : `
                        <p><strong>Justifications:</strong>${complianceData.justifications.map(j => `<p>&rarr; ${j}</p>`).join("")}</p>
                    `}
                    ${!complianceData.eligible ? `
                        <p><strong>Required Actions:</strong>${complianceData.requirements.map(r => `<p>&rarr; ${r}</p>`).join("")}</p>
                    ` : ""}
                    <p><strong>AI Recommendation: ${complianceData.eligible 
                        ? "Proceed with human authorization" 
                        : "Resolve issues before proceeding"}</strong></p>
                </div>
            `;
        },

        // Show step completed
        showStepCompleted: function(stepNumber, text) {
            const step = document.querySelector(`.step-${stepNumber}`);
            if (step) {
                step.innerHTML = `
                    <div class="step-number">${stepNumber}</div>
                    <div class="step-content">
                        <h3>${text}</h3>
                        <p class="completed">✓ Completed</p>
                    </div>
                `;
            }
        }
    };

    // ==========================================================================
    // EXPORT FOR INTEGRATION
    // ==========================================================================

    window.ProcurementWorkflow = WorkflowEngine;
    window.ProcurementUI = UI;

    // Auto-initialize when DOM is ready
    if (document.readyState !== "loading") {
        document.dispatchEvent(new Event("DOMContentLoaded"));
    } else {
        document.addEventListener("DOMContentLoaded", () => {
            // Wait for elements to be available
            setTimeout(() => {
                // Element readiness would be triggered by user interactions
            }, 100);
        });
    }

})();