/* GMT Procurement AI MVP - Application Logic */
(() => {
    "use strict";

    // ==========================================================================
    // DETERMINISTIC COMPLIANCE ENGINE (following Guide.md principles)
    // ==========================================================================
    // This engine enforces deterministic rules - it does NOT make legal decisions.
    // AI supports decisions; humans authorize them in the backend.
    // ==========================================================================

    const ComplianceEngine = {
        // Versioned thresholds would be loaded from a database in production
        // Using placeholder thresholds for demonstration
        thresholds: {
            "england": {
                "goods": 5000000,   // £5M for goods
                "services": 3000000, // £3M for services
                "works": 10000000,   // £10M for works
                "concessions": 500000 // £500k for concessions
            },
            "vat_rate": 0.20,       // 20% standard VAT
            "effective_date": "2026-07-13"  // Thresholds updated 13 July 2026
        },

        // Legal regime classification (deterministic, not LLM-based)
        classifyLegalRegime: function(project) {
            // Deterministic checks only - no LLM legal decisions
            const factors = {
                publiclyFunded: project.publiclyFunded || false,
                publicOversight: project.publicOversight || false,
                commercialBasis: project.commercialBasis || false
            };

            // Section 2 considerations from Procurement Act 2023
            let classification = "other"; // default

            if (factors.publiclyFunded && !factors.commercialBasis) {
                classification = "public_authority";
            } else if (factors.commercialBasis) {
                classification = "commercial";
            } else if (factors.publicOversight) {
                classification = "public_corporation";
            }

            return {
                regime: classification,
                rationale: `Deterministic classification based on: publiclyFunded=${factors.publiclyFunded}, publicOversight=${factors.publicOversight}, commercialBasis=${factors.commercialBasis}`
            };
        },

        // Contract value calculation (deterministic)
        calculateContractValue: function(project) {
            // Extract estimated value
            let estimatedValue = project.estimatedValue || 0;
            const vatInclusive = project.vatInclusive || false;

            // Add VAT if not inclusive
            let valueVatInclusive = estimatedValue;
            if (!vatInclusive) {
                valueVatInclusive = estimatedValue * (1 + this.thresholds.vat_rate);
            }

            // Include options and extensions (placeholder - would be populated from project data)
            const optionsValue = project.optionsValue || 0;
            const extensionsValue = project.extensionsValue || 0;

            const totalValue = valueVatInclusive + optionsValue + extensionsValue;

            return {
                baseValue: estimatedValue,
                vatInclusive,
                valueVatInclusive: Math.round(valueVatInclusive),
                optionsValue: Math.round(optionsValue),
                extensionsValue: Math.round(extensionsValue),
                totalValue: Math.round(totalValue),
                calculationMethod: `Base £${estimatedValue} + VAT ${vatInclusive ? 'included' : 'exclusive'} + options + extensions`
            };
        },

        // Contract threshold check (deterministic)
        checkThreshold: function(valueData, contractType) {
            const thresholds = this.thresholds.england;
            const threshold = thresholds[contractType] || thresholds.goods;

            return {
                withinThreshold: valueData.totalValue <= threshold,
                thresholdAmount: threshold,
                overage: valueData.totalValue - threshold,
                status: valueData.totalValue <= threshold ? "within" : "above threshold",
                message: valueData.totalValue <= threshold
                    ? `Within threshold (£${valueData.totalValue} <= £${threshold})`
                    : `ABOVE threshold (£${valueData.totalValue} > £${threshold}) - requires justification`
            };
        },

        // Procurement route eligibility (deterministic)
        checkRouteEligibility: function(classification, valueData, proposedRoute) {
            const eligibility = {
                eligible: false,
                justifications: [],
                requirements: [],
                humanConfirmation: true
            };

            // Route-specific deterministic checks

            // 1. Open competitive tender - always eligible if within value
            if (proposedRoute === "open_competitive_tender") {
                eligibility.eligible = valueData.withinThreshold || true; // open procedure always available
                eligibility.justifications.push("Open procedure available for all contract types per Procurement Act 2023");
                eligibility.requirements.push("Publish notice on Central Digital Platform");
                eligibility.requirements.push("Advertise for minimum specified period");
                eligibility.humanConfirmation = true; // Always needs human approval
            }

            // 2. Existing framework
            else if (proposedRoute === "existing_framework") {
                // In production: check against registered frameworks database
                eligibility.justifications.push("Framework eligibility to be verified against registered frameworks");
                eligibility.requirements.push("Verify framework is eligible for this authority category");
                eligibility.requirements.push("Confirm participating authorities");
                eligibility.humanConfirmation = true;
            }

            // 3. Competitive flexible procedure
            else if (proposedRoute === "competitive_flexible") {
                eligibility.justifications.push("Competitive flexible procedure allows multiple stages/dialogue");
                eligibility.requirements.push("Disclose negotiation process in tender notice");
                eligibility.requirements.push("Ensure fair treatment of all suppliers");
                eligibility.humanConfirmation = true;
            }

            // 4. Other permitted route
            else if (proposedRoute === "other_permitted") {
                eligibility.justifications.push("Other legally permitted route - requires documented justification");
                eligibility.requirements.push("Provide documented justification for non-standard route");
                eligibility.requirements.push("Obtain authorized approval from procurement officer");
                eligibility.humanConfirmation = true;
            }

            return eligibility;
        },

        // Record audit entry (immutable)
        recordAudit: function(entry) {
            const auditEntry = {
                timestamp: new Date().toISOString(),
                source: "Procurement AI MVP",
                ...entry
            };
            // In production: write to append-only database
            console.log("AUDIT:", JSON.stringify(auditEntry));
            return auditEntry;
        }
    };

    // ==========================================================================
    // APPLICATION STATE
    // ==========================================================================

    const AppState = {
        project: null,
        complianceResults: null,
        currentStep: 1,
        steps: [
            "project-setup",
            "requirements-extraction", 
            "legal-compliance",
            "route-selection",
            "market-engagement",
            "tender-publication",
            "formal-evaluation",
            "award-transparency",
            "contract-management"
        ]
    };

    // ==========================================================================
    // DOM ELEMENT REFERENCES
    // ==========================================================================

    const DOM = {
        // Setup section
        setupForm: document.getElementById("setup-form"),
        publiclyFunded: document.getElementById("publicly-funded"),
        publicOversight: document.getElementById("public-oversight"),
        commercialBasis: document.getElementById("commercial-basis"),
        estimatedValue: document.getElementById("estimated-value"),
        vatInclusive: document.getElementById("vat-inclusive"),
        optionsValue: document.getElementById("options-value"),
        extensionsValue: document.getElementById("extensions-value"),

        // Workflow section
        stepIndicators: document.querySelectorAll(".step"),
        nextBtn: document.getElementById("next-btn"),
        prevBtn: document.getElementById("prev-btn"),

        // Compliance engine
        engineStatus: document.getElementById("engine-status-text")
    };

    // ==========================================================================
    // INITIALIZATION
    // ==========================================================================

    function init() {
        // Set up event listeners
        DOM.setupForm.addEventListener("submit", handleSetupSubmit);
        DOM.nextBtn.addEventListener("click", handleNextStep);
        DOM.prevBtn.addEventListener("click", handlePrevStep);

        // Initialize step indicators
        updateStepIndicators(1);

        // Show initial status
        updateEngineStatus("ready");
    }

    // ==========================================================================
    // EVENT HANDLERS
    // ==========================================================================

    function handleSetupSubmit(e) {
        e.preventDefault();

        // Collect project data
        const project = {
            id: `proj-${Date.now()}`,
            name: document.getElementById("project-name").value || "Unnamed Project",
            description: document.getElementById("project-description").value || "",
            publiclyFunded: DOM.publiclyFunded.checked,
            publicOversight: DOM.publicOversight.checked,
            commercialBasis: DOM.commercialBasis.checked,
            estimatedValue: parseFloat(DOM.estimatedValue.value) || 0,
            vatInclusive: DOM.vatInclusive.checked,
            optionsValue: parseFloat(DOM.optionsValue.value) || 0,
            extensionsValue: parseFloat(DOM.extensionsValue.value) || 0,
            deliveryDestination: document.getElementById("delivery-destination").value || "UK",
            proposedRoute: "open_competitive_tender" // default
        };

        // Validate
        if (project.estimatedValue <= 0) {
            alert("Please enter a valid estimated value");
            return;
        }

        // Store project in state
        AppState.project = project;

        // Run compliance analysis
        runComplianceAnalysis(project);

        // Advance to next step
        advanceStep(2);
    }

    function runComplianceAnalysis(project) {
        // 1. Legal regime classification
        const legalRegime = ComplianceEngine.classifyLegalRegime(project);
        console.log("Legal Regime:", legalRegime);

        // 2. Contract value calculation
        const valueData = ComplianceEngine.calculateContractValue(project);
        console.log("Contract Value:", valueData);

        // 3. Threshold check
        const thresholdCheck = ComplianceEngine.checkThreshold(valueData, contractTypeToEnum(project.contractType || "goods"));
        console.log("Threshold Check:", thresholdCheck);

        // 3. Route eligibility
        const routeEligibility = ComplianceEngine.checkRouteEligibility(
            legalRegime,
            valueData,
            project.proposedRoute || "open_competitive_tender"
        );
        console.log("Route Eligibility:", routeEligibility);

        // 4. Record audit
        ComplianceEngine.recordAudit({
            action: "compliance_analysis",
            projectId: project.id,
            legalRegime: legalRegime.regime,
            estimatedValue: project.estimatedValue,
            vatInclusive: project.vatInclusive,
            totalValue: valueData.totalValue,
            proposedRoute: project.proposedRoute,
            thresholdCheck: thresholdCheck.status,
            routeEligibility: routeEligibility.eligible,
            timestamp: new Date().toISOString()
        });

        // Store results
        AppState.complianceResults = {
            legalRegime,
            valueData,
            thresholdCheck,
            routeEligibility
        };

        // Update UI
        updateComplianceUI(legalRegime, valueData, thresholdCheck, routeEligibility);
    }

    function contractTypeToEnum(type) {
        const map = { goods: "goods", services: "services", works: "works", concessions: "concessions" };
        return map[type] || "goods";
    }

    function advanceStep(stepNumber) {
        AppState.currentStep = stepNumber;
        updateStepIndicators(stepNumber);

        // Hide/show steps based on number
        DOM.stepIndicators.forEach((step, index) => {
            step.classList.toggle("active", index + 1 <= stepNumber);
        });

        // Enable/disable navigation
        DOM.nextBtn.disabled = stepNumber >= AppState.steps.length;
        DOM.prevBtn.disabled = stepNumber <= 1;
    }

    function updateStepIndicators(stepNumber) {
        DOM.stepIndicators.forEach((step, index) => {
            if (index + 1 <= stepNumber) {
                step.classList.add("active");
            } else {
                step.classList.remove("active");
            }
        });
    }

    function handleNextStep() {
        if (AppState.currentStep < AppState.steps.length) {
            advanceStep(AppState.currentStep + 1);
        }
    }

    function handlePrevStep() {
        if (AppState.currentStep > 1) {
            advanceStep(AppState.currentStep - 1);
        }
    }

    function updateComplianceUI(legalRegime, valueData, thresholdCheck, routeEligibility) {
        const engineStatus = document.getElementById("engine-status");
        const complianceResults = document.getElementById("compliance-results") || createComplianceResults();

        // Update engine status
        updateEngineStatus("analyzed");

        // Display results
        engineStatus.innerHTML = `
            <div class="result-card">
                <h4>Legal Regime: <span>${legalRegime.regime}</span></h4>
                <p>${legalRegime.rationale}</p>
                
                <h4>Contract Value: <span>£${valueData.totalValue}</span></h4>
                <p>${valueData.calculationMethod}</p>
                
                <h4>Threshold: <span>${thresholdCheck.status}</span></h4>
                <p>${thresholdCheck.message}</p>
                
                <h4>Route: <span>${routeEligibility.proposedRoute}</span></h4>
                <p>${routeEligibility.eligible ? "Eligible - AI recommendation" : "Not eligible - issues identified"}</p>
                
                <p>${routeEligibility.eligible ? 
                    "⚠️ AI recommendation only: Human procurement officer must approve before proceeding" :
                    "⚠️ Required actions: " + routeEligibility.requirements.join("; ")}</p>
            </div>
        `;
    }

    function updateEngineStatus(status) {
        const statuses = {
            ready: "Ready",
            analyzing: "Analyzing...",
            ready: "Ready",
            analyzed: "Analysis Complete"
        };
        const statusText = statuses[status] || status;
        if (DOM.engineStatus) {
            DOM.engineStatus.textContent = statusText;
        }
    }

    function createComplianceResults() {
        const results = document.createElement("div");
        results.id = "compliance-results";
        results.className = "compliance-results";
        const engineStatus = document.getElementById("engine-status");
        if (engineStatus) {
            engineStatus.parentElement.appendChild(results);
        }
        return results;
    }

    // ==========================================================================
    // START APPLICATION
    // ==========================================================================

    // Initialize on DOMContentLoaded
    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", init);
    } else {
        init();
    }

    // Export for testing/inspection
    window.ProcurementAI = { ComplianceEngine, AppState };

})();