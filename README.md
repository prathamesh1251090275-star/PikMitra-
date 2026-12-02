# Peek Mitra (पीक मित्र) - Maharashtra Crop Recommendation & Advisory System

A React and Vite web application for farmers across Maharashtra providing data-driven crop suitability recommendations, economics forecasting, and smart soil testing advisory.

## Features

- **Tehsil-Level Precision**: Granular recommendations covering 33 districts and 300+ tehsils across Maharashtra with 15-year weather analysis and local soil agro-climatic scoring.
- **Find Crop for Me (माझ्यासाठी पीक शोधा)**: Personalized crop suitability scoring factoring in land size (Acre / Guntha / Hectare), soil type (Black / Red / Rocky / Mixed), water sources (Rainfed / Limited / Canal / Drip), and seasons.
- **Smart Soil Lab (स्मार्ट सॉईल लॅब)**: Precision crop match and ICAR/SHC standard nutrient gap analysis from laboratory soil test reports (pH, Electrical Conductivity, Organic Carbon, Available Nitrogen, Phosphorus, Potassium).
- **Economic Feasibility & Cost-Profit Analysis**: Scaled input cost estimates, gross revenue projections, and net profit ranges per crop for the farmer's exact acreage.
- **Crop Verification (माझे पीक तपासा)**: Check any specific crop with interactive radial gauge and diagnostic factor breakdown (Soil, Rain, Temperature, Irrigation, Market).
- **Comparison Tool (पीक तुलना)**: Head-to-head comparison of top crop contenders across suitability, input costs, yields, water demands, and profitability.
- **Bilingual Interface**: Native Marathi (मराठी) and English support with Text-to-Speech audio read-aloud functionality for farmers.
- **Crop Facts & Catalog**: Searchable encyclopedia of over 50+ crop varieties spanning Cereals, Pulses, Oilseeds, Cash Crops, Fruits, and Vegetables.

## Technology Stack

- **Framework**: React 19, React Router v7
- **Bundler & Dev Server**: Vite 6 (running on port 3000)
- **Icons**: Lucide React
- **Typography**: Mukta & Poppins
- **State & Storage**: React Context API with LocalStorage caching

## Development

```bash
npm install
npm run dev
```

Build for production:
```bash
npm run build
```
