// Simple test to check if the projects.js file has syntax errors
const fs = require('fs');
try {
    const content = fs.readFileSync('static/projects.js', 'utf8');
    // Try to parse it
    const vm = require('vm');
    const script = new vm.Script(content, { filename: 'projects.js' });
    console.log('Syntax OK');
} catch (e) {
    console.error('Syntax Error:', e.message);
    console.log('Line:', e.lineNumber);
    console.log('Column:', e.columnNumber);
}