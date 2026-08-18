import Navbar from "../app/components/Navbar";
import Hero from "../app/components/Hero";
import Problem from "../app/components/Problem";
import HowItWorks from "../app/components/HowItWorks";
import Architecture from "../app/components/Architecture";
import ReviewExample from "../app/components/ReviewExample";
import Features from "../app/components/Features";
import CTASection from "../app/components/CTASection";
import Footer from "../app/components/Footer";

function App() {
  return (
    <main className="min-h-screen bg-[var(--bg-primary)]">
      <Navbar />
      <Hero />
      <Problem />
      <HowItWorks />
      <Architecture />
      <ReviewExample />
      <Features />
      <CTASection />
      <Footer />
    </main>
  );
}

export default App;